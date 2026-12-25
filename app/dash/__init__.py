import io
import re
from collections import Counter
from datetime import date

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, send_file, session, url_for
from markupsafe import Markup

from auth import correo_admin, login_requerido, nombre_admin, nombre_de, usuarios
from nucleo import almacen
from nucleo import correo as correos
from nucleo import mensajes
from web import EMPRESA
from . import (catalogo, clientes, cotizaciones, favoritos, fotos, glpi, indicadores, notificaciones, pdf_cotizacion,
               permisos, produccion, proveedores, ventas)

# Blueprint del panel administrativo
dashboard_bp = Blueprint('dashboard', __name__, url_prefix='/dashboard')


# Menú lateral: (clave, texto, icono de Font Awesome)
# 'inicio' es la vista general; las demás claves son secciones del panel.
# Cada usuario arma sus Favoritos con la estrella de cada opción (dash/favoritos.py)
MENU = [
    {'grupo': 'Dashboard', 'icono': 'fa-gauge-high', 'items': [
        ('inicio', 'Vista general', 'fa-chart-pie'),
    ]},
    {'grupo': 'Comercial', 'icono': 'fa-briefcase', 'items': [
        ('clientes', 'Clientes', 'fa-users'),
        ('cotizaciones', 'Cotizaciones', 'fa-file-signature'),
        ('ventas', 'Órdenes de compra', 'fa-cart-shopping'),
    ]},
    {'grupo': 'Taller', 'icono': 'fa-scissors', 'items': [
        ('produccion', 'Producción', 'fa-shirt'),
    ]},
    {'grupo': 'Facturación', 'icono': 'fa-file-invoice-dollar', 'items': [
        ('facturas', 'Facturas', 'fa-file-invoice'),
    ]},
    {'grupo': 'Inventario', 'icono': 'fa-boxes-stacked', 'items': [
        ('productos', 'Productos', 'fa-box-open'),
        ('servicios', 'Servicios', 'fa-layer-group'),
        ('proveedores', 'Proveedores', 'fa-truck-field'),
    ]},
    {'grupo': 'Soporte', 'icono': 'fa-headset', 'items': [
        ('tickets', 'Tickets (GLPI)', 'fa-ticket'),
    ]},
    {'grupo': 'Usuarios y accesos', 'icono': 'fa-user-shield', 'items': [
        ('usuarios', 'Usuarios', 'fa-user-gear'),
    ]},
    {'grupo': 'Configuración', 'icono': 'fa-gear', 'items': [
        ('roles', 'Roles y permisos', 'fa-user-lock'),
        ('configuracion', 'General', 'fa-sliders'),
    ]},
]

SECCIONES = {clave: texto for g in MENU for clave, texto, _ in g['items']}
OPCIONES = {clave: (clave, texto, icono) for g in MENU for clave, texto, icono in g['items']}


def enlace_menu(clave):
    return url_for('dashboard.dash_view') if clave == 'inicio' else url_for('dashboard.seccion', nombre=clave)


def menu_visible(rol, usuario=None):
    # Solo muestra las opciones que el rol puede ver ('inicio' siempre se ve)
    visible = lambda clave: clave == 'inicio' or permisos.puede(rol, clave, 'ver')
    grupos = []
    for g in MENU:
        items = [i for i in g['items'] if visible(i[0])]
        if items:
            grupos.append({**g, 'items': items})
    favs = [OPCIONES[c] for c in favoritos.de_usuario(usuario) if c in OPCIONES and visible(c)]
    return grupos, favs


# Colores de los gráficos (en el mismo orden en que aparecen las categorías)
COLORES = ['#2bb3a3', '#3b82f6', '#b5f04a', '#f59e0b', '#ef6351', '#a78bfa']
COLORES_ESTADO = {'Pagada': '#4caf6e', 'Pendiente': '#f59e0b', 'Vencida': '#ef6351'}


def resumen(titulo, conteo, colores=None):
    # Convierte un Counter en los datos que necesita el gráfico de dona
    total = sum(conteo.values())
    partes = []
    for i, (nombre, cantidad) in enumerate(conteo.most_common()):
        color = (colores or {}).get(nombre, COLORES[i % len(COLORES)])
        partes.append({'nombre': nombre, 'cantidad': cantidad, 'color': color,
                       'porcentaje': cantidad * 100 / total})
    return {'titulo': titulo, 'total': total, 'partes': partes}


@dashboard_bp.app_template_filter('pesos')
def formato_pesos(valor):
    return '$ ' + f'{valor:,.0f}'.replace(',', '.')


@dashboard_bp.context_processor
def datos_panel():
    rol = session.get('rol')
    menu, favs = menu_visible(rol, session.get('usuario'))
    alertas_tickets = 0
    if permisos.puede(rol, 'tickets', 'ver'):
        alertas_tickets = glpi.resumen(glpi.obtener()[0])['alertas']
    nombre_completo, nombre_corto = nombre_de(session.get('usuario'))
    return {
        'menu': menu,
        'favoritos': favs,
        'nombre_usuario': nombre_completo,
        'nombre_corto': nombre_corto,
        'claves_favoritas': [f[0] for f in favs],
        'usuario': session.get('usuario'),
        'rol_nombre': permisos.NOMBRES_ROL.get(rol, ''),
        'puede': lambda modulo, accion='ver': permisos.puede(rol, modulo, accion),
        'alertas': sum(1 for f in ventas.para_panel() if f['estado'] == 'Vencida'),
        'alertas_tickets': alertas_tickets,
        # Recién inició sesión: la página muestra el aviso con las notificaciones (una sola vez)
        'aviso_inicio': session.pop('aviso_inicio', False),
        'documento_de': clientes.documento_de,  # "NIT 900123456-7" / "CC 1020304050"
    }


@dashboard_bp.errorhandler(403)
def sin_permiso(error):
    return render_template('dash/seccion.html', activo=None, titulo='Acceso denegado',
                           icono='fa-lock', mensaje='Tu rol no tiene permiso para ver esta sección.'), 403


# Áreas de la vista general de cada perfil (en este orden). Los perfiles que no están
# aquí (o no tienen permiso para ninguna área) ven accesos directos a sus secciones.
INICIO_POR_ROL = {
    'superadmin': ['ventas', 'produccion', 'facturacion', 'inventario', 'soporte'],
    'admin': ['ventas', 'produccion', 'facturacion', 'inventario', 'soporte'],
    'vendedor': ['ventas'],
    'produccion': ['produccion'],
    'auxiliar': ['inventario'],
}
# Permiso que se necesita para ver cada área
PERMISO_AREA = {'facturacion': ('facturas',), 'ventas': ('cotizaciones', 'ventas'),
                'produccion': ('produccion',),
                'soporte': ('tickets',), 'inventario': ('productos',)}
DIAS_SEMANA = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']
MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
         'noviembre', 'diciembre']


@dashboard_bp.route('/')
@login_requerido
def dash_view():
    rol, usuario = session['rol'], session['usuario']
    secciones = [a for a in INICIO_POR_ROL.get(rol, [])
                 if any(permisos.puede(rol, m) for m in PERMISO_AREA[a])]
    hoy = date.today()
    datos = {'activo': 'inicio', 'secciones': secciones,
             'hoy_texto': f'{DIAS_SEMANA[hoy.weekday()]} {hoy.day} de {MESES[hoy.month - 1]}'}

    if 'facturacion' in secciones:
        facturas = ventas.para_panel()
        datos.update({
            'graficos': [
                resumen('Estado de facturas', Counter(f['estado'] for f in facturas), COLORES_ESTADO),
                resumen('Lo que más se factura', Counter(f['servicio'] for f in facturas)),
                resumen('Facturas por vendedor', Counter(f['vendedor'] for f in facturas)),
            ],
            'facturas': facturas, 'colores_estado': COLORES_ESTADO,
            'valor_max': max([f['valor'] for f in facturas] + [1]),
            'por_cobrar': sum(f['valor'] for f in facturas if f['estado'] in ('Pendiente', 'Vencida')),
            'facturas_vencidas': sum(1 for f in facturas if f['estado'] == 'Vencida'),
        })
    if 'ventas' in secciones:
        # El perfil Ventas ve solo lo suyo; el administrador ve el total de la empresa
        datos['ventas_propias'] = rol == 'vendedor'
        datos['ventas_ind'] = indicadores.de_ventas(usuario if datos['ventas_propias'] else None)
    if 'produccion' in secciones:
        datos['produccion_ind'] = indicadores.de_produccion()
    if 'soporte' in secciones:
        datos['soporte_ind'] = indicadores.de_soporte()
    if 'inventario' in secciones:
        datos['inventario_ind'] = indicadores.de_inventario()

    # Un rol puede tener una vista propia en templates/dash/inicio/<rol>.html
    return render_template([f'dash/inicio/{rol}.html', 'dash/inicio/panel.html'], **datos)


@dashboard_bp.route('/favoritos', methods=['POST'])
@login_requerido
def favoritos_alternar():
    """Agrega o quita una opción de los favoritos del usuario. Devuelve la lista para redibujar el menú."""
    rol = session['rol']
    clave = str((request.get_json(silent=True) or {}).get('clave', ''))
    if clave not in OPCIONES or not (clave == 'inicio' or permisos.puede(rol, clave, 'ver')):
        return jsonify(ok=False, error='Esa opción no existe en tu menú.'), 400
    _, error = favoritos.alternar(session['usuario'], clave)
    _, favs = menu_visible(rol, session['usuario'])
    return jsonify(ok=error is None, error=error,
                   favoritos=[{'clave': c, 'texto': t, 'icono': i, 'url': enlace_menu(c)} for c, t, i in favs])


@dashboard_bp.route('/roles', methods=['GET', 'POST'])
@login_requerido
def roles():
    rol_actual = session['rol']
    if not permisos.puede(rol_actual, 'roles', 'ver'):
        abort(403)

    seleccionado = request.values.get('rol', 'admin')
    if seleccionado not in permisos.NOMBRES_ROL:
        seleccionado = 'admin'

    if request.method == 'POST':
        if not permisos.puede(rol_actual, 'roles', 'editar'):
            abort(403)
        nombre = permisos.NOMBRES_ROL[seleccionado]
        if seleccionado == 'superadmin':
            flash('Los permisos del Superadministrador no se pueden modificar.', 'error')
        elif request.form.get('accion') == 'restablecer':
            permisos.restablecer_rol(seleccionado)
            flash(f'Se restablecieron los permisos iniciales de {nombre}.', 'ok')
        else:
            # Los checkbox llegan como "modulo:accion"
            nuevos = {}
            for valor in request.form.getlist('permiso'):
                modulo, _, accion = valor.partition(':')
                nuevos.setdefault(modulo, []).append(accion)
            permisos.actualizar_rol(seleccionado, nuevos)
            flash(f'Permisos de {nombre} guardados.', 'ok')
        return redirect(url_for('dashboard.roles', rol=seleccionado))

    resumen_roles = {clave: permisos.permisos_de(clave) for clave, _, _ in permisos.ROLES}
    return render_template('dash/roles.html', activo='roles',
                           roles=permisos.ROLES, acciones=permisos.ACCIONES, modulos=permisos.MODULOS,
                           seleccionado=seleccionado, permisos_rol=resumen_roles[seleccionado],
                           resumen_roles=resumen_roles,
                           puede_editar=permisos.puede(rol_actual, 'roles', 'editar') and seleccionado != 'superadmin')


@dashboard_bp.route('/usuarios', methods=['GET', 'POST'])
@login_requerido
def usuarios_view():
    rol_actual = session['rol']
    if not permisos.puede(rol_actual, 'usuarios', 'ver'):
        abort(403)
    puede_crear = permisos.puede(rol_actual, 'usuarios', 'crear')
    puede_editar = permisos.puede(rol_actual, 'usuarios', 'editar')

    # Solo el superadministrador puede crear, editar o nombrar superadministradores
    roles_asignables = [r for r in permisos.ROLES if r[0] != 'superadmin' or rol_actual == 'superadmin']
    errores, formulario = {}, {}

    if request.method == 'POST':
        usuario_id = request.form.get('id', type=int)
        actual = usuarios.obtener(usuario_id) if usuario_id else None
        if (usuario_id and (not puede_editar or actual is None)) or (not usuario_id and not puede_crear):
            abort(403)
        if actual and actual['rol'] == 'superadmin' and rol_actual != 'superadmin':
            abort(403)
        contrasena = request.form.get('contrasena', '')
        datos, errores = usuarios.validar(
            request.form, {r[0] for r in roles_asignables}, usuario_id,
            contrasena, request.form.get('confirmacion', ''), exigir_clave=not usuario_id)
        # Nadie se quita a sí mismo el acceso por error
        if actual and actual['correo'] == session['usuario']:
            if actual['rol'] == 'superadmin' and datos['rol'] != 'superadmin':
                errores['rol'] = 'No puedes quitarte el rol de Superadministrador.'
        formulario = {**datos, 'id': usuario_id or ''}
        if not errores:
            if usuario_id:
                guardado = usuarios.actualizar(usuario_id, datos, contrasena)
                if actual['correo'] == session['usuario']:
                    session['usuario'] = guardado['correo']  # si cambió su propio correo
                flash(f"Usuario {guardado['nombre']} actualizado"
                      f"{' y con contraseña nueva' if contrasena else ''}.", 'ok')
            else:
                guardado = usuarios.crear(datos, contrasena)
                flash(f"Usuario {guardado['nombre']} creado como {permisos.NOMBRES_ROL[guardado['rol']]}.", 'ok')
            return redirect(url_for('dashboard.usuarios_view'))

    lista = usuarios.listar()
    return render_template('dash/usuarios.html', activo='usuarios', lista=lista,
                           admin_correo=correo_admin(), admin_nombre=nombre_admin(), separar=usuarios.separar,
                           nombres_rol=permisos.NOMBRES_ROL, para_formulario=usuarios.para_formulario,
                           roles_asignables=roles_asignables, puede_crear=puede_crear, puede_editar=puede_editar,
                           rol_actual=rol_actual, errores=errores, formulario=formulario,
                           largo_minimo=usuarios.LARGO_MINIMO, canal_mensajes=mensajes.proveedor(),
                           largo_motivo=usuarios.LARGO_MOTIVO,
                           bloqueados=sum(1 for u in lista if not u['activo']))


@dashboard_bp.route('/usuarios/<int:usuario_id>/<any(bloquear, desbloquear):accion>', methods=['POST'])
@login_requerido
def usuario_bloqueo(usuario_id, accion):
    """Bloquea la cuenta de quien sale de la empresa (o la vuelve a activar)."""
    rol_actual = session['rol']
    if not permisos.puede(rol_actual, 'usuarios', 'editar'):
        abort(403)
    actual = usuarios.obtener(usuario_id)
    if actual is None:
        flash('Ese usuario ya no existe.', 'error')
        return redirect(url_for('dashboard.usuarios_view'))
    # Solo el superadministrador bloquea a otro superadministrador
    if actual['rol'] == 'superadmin' and rol_actual != 'superadmin':
        abort(403)
    if actual['correo'] == session['usuario']:
        flash('No puedes bloquear tu propia cuenta.', 'error')
        return redirect(url_for('dashboard.usuarios_view'))

    if accion == 'bloquear':
        motivo = ' '.join(request.form.get('motivo', '').split())
        if not motivo:
            flash(f"Escribe el motivo para bloquear a {actual['nombre']}.", 'error')
            return redirect(url_for('dashboard.usuarios_view'))
        usuarios.bloquear(usuario_id, motivo, session['usuario'])
        flash(f"{actual['nombre']} quedó bloqueado: ya no puede entrar al panel y su sesión abierta se cerró.", 'ok')
    else:
        usuarios.desbloquear(usuario_id)
        flash(f"{actual['nombre']} quedó activo de nuevo y puede entrar con su contraseña.", 'ok')
    return redirect(url_for('dashboard.usuarios_view'))


@dashboard_bp.route('/tickets', methods=['GET', 'POST'])
@login_requerido
def tickets():
    if not permisos.puede(session['rol'], 'tickets', 'ver'):
        abort(403)
    puede_crear = permisos.puede(session['rol'], 'tickets', 'crear')
    errores, formulario = {}, {}

    if request.method == 'POST':
        if not puede_crear:
            abort(403)
        formulario = {k: request.form.get(k, '') for k in ('titulo', 'descripcion', 'cliente', 'tipo', 'urgencia')}
        tipo = request.form.get('tipo', type=int)
        urgencia = request.form.get('urgencia', type=int)
        errores = glpi.validar_ticket(formulario['titulo'], formulario['descripcion'], tipo, urgencia)
        if not errores and not glpi.configurado():
            errores['general'] = 'GLPI no está configurado: el ticket no se puede enviar todavía.'
        if not errores:
            try:
                numero = glpi.crear_ticket(formulario['titulo'], formulario['descripcion'], tipo, urgencia,
                                           formulario['cliente'], session['usuario'])
            except RuntimeError as error:
                errores['general'] = str(error)
            else:
                flash(f'Ticket #{numero} creado en GLPI.', 'ok')
                return redirect(url_for('dashboard.tickets', estado='nuevos'))

    lista, origen, error = glpi.obtener()
    filtro = request.args.get('estado', 'alertas')
    filtros = {
        'alertas': lambda t: t['estado'] in (glpi.NUEVO, glpi.PENDIENTE),
        'nuevos': lambda t: t['estado'] == glpi.NUEVO,
        'pendientes': lambda t: t['estado'] == glpi.PENDIENTE,
        'en_curso': lambda t: t['estado'] in (glpi.ASIGNADO, glpi.PLANIFICADO),
        'todos': lambda t: True,
    }
    visibles = [t for t in lista if filtros.get(filtro, filtros['alertas'])(t)]
    return render_template('dash/tickets.html', activo='tickets', tickets=visibles,
                           resumen=glpi.resumen(lista), origen=origen, error=error, filtro=filtro,
                           ultimo_nuevo=max((t['id'] for t in lista if t['estado'] == glpi.NUEVO), default=0),
                           estados=glpi.ESTADOS, prioridades=glpi.PRIORIDADES, url_ticket=glpi.url_ticket,
                           puede_crear=puede_crear, glpi_configurado=glpi.configurado(),
                           tipos=glpi.TIPOS, urgencias=glpi.URGENCIAS, errores=errores, formulario=formulario)


def _exigir(modulo, accion='ver'):
    if not permisos.puede(session['rol'], modulo, accion):
        abort(403)


@dashboard_bp.route('/notificaciones.json')
@login_requerido
def notificaciones_json():
    """Lo que el usuario debe atender, para la campana y el aviso al iniciar sesión."""
    return jsonify(notificaciones.para(session['rol'], session['usuario']))


@dashboard_bp.route('/tickets/resumen.json')
@login_requerido
def tickets_resumen():
    # Lo consulta el navegador cada minuto para mostrar alertas nuevas
    if not permisos.puede(session['rol'], 'tickets', 'ver'):
        abort(403)
    return jsonify(glpi.resumen(glpi.obtener()[0]))


# ---------------------------------------------------------------- Clientes

CAMPOS_CLIENTE = ('tipo_persona', 'nombre', 'tipo_documento', 'documento', 'representante_legal', 'contacto',
                  'correo', 'telefono', 'relacion', 'contrato_numero', 'contrato_inicio', 'contrato_fin',
                  'compra_referencia', 'compra_fecha')


def _resumen_clientes():
    """{cliente_id: {'cotizaciones': n, 'comprado': total de sus órdenes vigentes}}"""
    por_cliente = {}
    vacio = lambda: {'cotizaciones': 0, 'comprado': 0}
    for c in cotizaciones.listar():
        if c.get('cliente_id'):
            por_cliente.setdefault(c['cliente_id'], vacio())['cotizaciones'] += 1
    for o in ventas.listar_ordenes():
        if o['cliente'].get('id') and o['estado'] != 'anulada':
            por_cliente.setdefault(o['cliente']['id'], vacio())['comprado'] += o['totales']['total']
    return por_cliente


def _pagina_clientes(**extra):
    rol = session['rol']
    filtro_tipo = request.args.get('tipo', '')
    filtro_relacion = request.args.get('relacion', '')
    lista = [c for c in clientes.listar_clientes()
             if (not filtro_tipo or c.get('tipo_persona', 'juridica') == filtro_tipo)
             and (not filtro_relacion or c.get('relacion', 'contrato') == filtro_relacion)]
    datos = {
        'activo': 'clientes', 'lista': lista, 'resumen': _resumen_clientes(),
        'total_clientes': len(clientes.listar_clientes()),
        'filtro_tipo': filtro_tipo, 'filtro_relacion': filtro_relacion,
        'tipos_persona': clientes.TIPOS_PERSONA, 'tipos_documento': clientes.TIPOS_DOCUMENTO,
        'relaciones': clientes.RELACIONES,
        'puede_crear': permisos.puede(rol, 'clientes', 'crear'),
        'puede_editar': permisos.puede(rol, 'clientes', 'editar'),
        'puede_eliminar': permisos.puede(rol, 'clientes', 'eliminar'),
        'errores': {}, 'formulario': {},
    }
    datos.update(extra)
    return render_template('dash/clientes.html', **datos)


@dashboard_bp.route('/clientes')
@login_requerido
def clientes_view():
    _exigir('clientes')
    return _pagina_clientes()


@dashboard_bp.route('/clientes/guardar', methods=['POST'])
@login_requerido
def clientes_guardar():
    cliente_id = request.form.get('id') or None
    _exigir('clientes', 'editar' if cliente_id else 'crear')
    formulario = {k: request.form.get(k, '') for k in CAMPOS_CLIENTE}
    formulario['id'] = cliente_id or ''
    errores = clientes.validar_cliente(formulario, cliente_id)
    archivo = request.files.get('contrato')
    contenido, error_pdf = clientes.validar_contrato(archivo)
    if error_pdf:
        errores['contrato'] = error_pdf
    if errores:
        return _pagina_clientes(errores=errores, formulario=formulario), 400

    contrato = {'contenido': contenido, 'nombre': archivo.filename} if contenido else None
    cliente = clientes.guardar_cliente(formulario, contrato, cliente_id, session['usuario'])
    if cliente is None:
        abort(404)
    flash(f"Cliente {cliente['nombre']} {'actualizado' if cliente_id else 'creado'}.", 'ok')
    return redirect(url_for('dashboard.clientes_view'))


@dashboard_bp.route('/clientes/<cliente_id>/eliminar', methods=['POST'])
@login_requerido
def clientes_eliminar(cliente_id):
    _exigir('clientes', 'eliminar')
    cliente, error = clientes.eliminar_cliente(cliente_id)
    flash(error or f"Cliente {cliente['nombre']} eliminado.", 'error' if error else 'ok')
    return redirect(url_for('dashboard.clientes_view'))


@dashboard_bp.route('/clientes/<cliente_id>/contrato')
@login_requerido
def clientes_contrato(cliente_id):
    _exigir('clientes')
    cliente = clientes.obtener_cliente(cliente_id)
    ruta = clientes.ruta_contrato(cliente)
    if ruta is None:
        abort(404)
    nombre = re.sub(r'[^\w.\- ]', '_', cliente.get('contrato_nombre') or 'contrato.pdf')
    return send_file(ruta, mimetype='application/pdf', download_name=nombre)


# ---------------------------------------------------------------- Productos y servicios

def _pagina_catalogo(tipo, **extra):
    rol = session['rol']
    cfg = catalogo.CATALOGOS[tipo]
    filtro = request.args.get('categoria', '')
    filtro_proveedor = request.args.get('proveedor', '')
    todos = catalogo.listar(tipo)
    lista = [x for x in todos if (not filtro or x.get('categoria') == filtro)
             and (not filtro_proveedor or x.get('proveedor_id') == filtro_proveedor)]
    lista_proveedores = proveedores.listar() if tipo != 'servicios' else []
    datos = {
        'activo': tipo, 'tipo': tipo, 'cfg': cfg, 'lista': lista, 'filtro_categoria': filtro,
        'filtro_proveedor': filtro_proveedor,
        'proveedores_lista': lista_proveedores, 'nombres_proveedor': {p['id']: p['nombre'] for p in lista_proveedores},
        'categorias': next(c[3] for c in cfg['campos'] if c[0] == 'categoria'),
        'total': len(todos), 'inactivos': sum(1 for x in todos if not x.get('activo', True)),
        'stock_bajo': [x for x in todos if tipo == 'productos' and x.get('activo', True)
                       and x.get('stock_minimo') and x.get('stock', 0) <= x['stock_minimo']],
        'ver_costo': permisos.puede(rol, tipo, 'editar'),
        'puede_crear': permisos.puede(rol, tipo, 'crear'),
        'puede_editar': permisos.puede(rol, tipo, 'editar'),
        'puede_eliminar': permisos.puede(rol, tipo, 'eliminar'),
        'errores': {}, 'formulario': {}, 'errores_entrada': {}, 'entrada': {},
        'todos_productos': [x for p in todos for x in catalogo.expandir(p)] if tipo == 'productos' else [], 'precios_de': catalogo.precios_de,
        'siguiente_codigo': catalogo.siguiente_codigo(tipo), 'maximo_fotos': fotos.MAXIMO,
        'nombre_variante': catalogo.nombre_variante, 'por_encargo': catalogo.POR_ENCARGO, 'no_publicar': catalogo.NO_PUBLICAR,
    }
    datos.update(extra)
    return render_template('dash/catalogo.html', **datos)


@dashboard_bp.route('/<any(productos, servicios):tipo>')
@login_requerido
def catalogo_view(tipo):
    _exigir(tipo)
    return _pagina_catalogo(tipo)


@dashboard_bp.route('/<any(productos, servicios):tipo>/guardar', methods=['POST'])
@login_requerido
@almacen.bloqueo()
def catalogo_guardar(tipo):
    item_id = request.form.get('id') or None
    _exigir(tipo, 'editar' if item_id else 'crear')
    datos, errores = catalogo.validar(tipo, request.form, item_id)
    anterior = catalogo.obtener(tipo, item_id) if item_id else None
    if item_id and anterior is None:
        abort(404)
    if tipo == 'productos':
        actuales = (anterior or {}).get('fotos', [])
        quitar = [f for f in actuales if f in request.form.getlist('quitar_foto')]
        nuevas, error_fotos = fotos.validar(request.files.getlist('fotos_nuevas'), len(actuales) - len(quitar))
        if error_fotos:
            errores['fotos'] = error_fotos
    if errores:
        formulario = {**request.form.to_dict(), 'id': item_id or '', 'fotos': (anterior or {}).get('fotos', [])}
        return _pagina_catalogo(tipo, errores=errores, formulario=formulario), 400
    if tipo == 'productos':
        datos['fotos'] = [f for f in actuales if f not in quitar] + fotos.guardar(nuevas)
    item = catalogo.guardar(tipo, datos, item_id, session['usuario'])
    if item is None:
        abort(404)
    if tipo == 'productos':
        fotos.eliminar(quitar)
        # Los cambios de existencias hechos a mano también quedan en los movimientos
        ventas.registrar_ajuste(catalogo.existencias(anterior), catalogo.existencias(item), session['usuario'],
                                nuevo=anterior is None)
    flash(f"{catalogo.CATALOGOS[tipo]['singular'].capitalize()} {item['codigo']} {'actualizado' if item_id else 'creado'}.", 'ok')
    return redirect(url_for('dashboard.catalogo_view', tipo=tipo))


@dashboard_bp.route('/<any(productos, servicios):tipo>/<item_id>/eliminar', methods=['POST'])
@login_requerido
def catalogo_eliminar(tipo, item_id):
    _exigir(tipo, 'eliminar')
    item = catalogo.eliminar(tipo, item_id)
    if item:
        fotos.eliminar(item.get('fotos', []))
    # Las cotizaciones ya hechas guardan su propia copia del nombre y el precio
    flash(f"{item['nombre']} eliminado del catálogo." if item else 'Ese registro ya no existe.', 'ok' if item else 'error')
    return redirect(url_for('dashboard.catalogo_view', tipo=tipo))


# ---------------------------------------------------------------- Cotizaciones

def _cotizacion(cot_id):
    cot = cotizaciones.obtener(cot_id)
    if cot is None:
        abort(404)
    return cot


@dashboard_bp.route('/cotizaciones')
@login_requerido
def cotizaciones_view():
    _exigir('cotizaciones')
    filtro = request.args.get('estado', '')
    todas = cotizaciones.listar()
    rol = session['rol']
    return render_template(
        'dash/cotizaciones.html', activo='cotizaciones', filtro=filtro, estados=cotizaciones.ESTADOS,
        lista=[c for c in todas if not filtro or c['estado_actual'] == filtro], resumen=cotizaciones.resumen(todas),
        puede_crear=permisos.puede(rol, 'cotizaciones', 'crear'),
        puede_editar=permisos.puede(rol, 'cotizaciones', 'editar'),
        puede_eliminar=permisos.puede(rol, 'cotizaciones', 'eliminar'))


def _editor(formulario, cot=None, errores=None):
    lista = clientes.listar_clientes()
    # Al elegir un cliente, el editor sugiere su contacto como "Atención"
    contactos = {c['id']: {'contacto': c.get('contacto') or (c['nombre'] if c.get('tipo_persona') == 'natural' else ''),
                           'contacto_correo': c.get('correo', ''), 'contacto_telefono': c.get('telefono', '')}
                 for c in lista}
    return render_template(
        'dash/cotizacion_editor.html', activo='cotizaciones', formulario=formulario, cot=cot, contactos=contactos,
        errores=errores or {}, clientes_lista=lista, catalogo_items=catalogo.para_cotizar(),
        formas_pago=cotizaciones.FORMAS_PAGO,
        puede_catalogo=permisos.puede(session['rol'], 'productos', 'crear'))


def _guardar_cotizacion(cot=None):
    datos, errores = cotizaciones.validar(request.form, request.form.get('items_json'))
    if errores:
        return _editor(datos, cot, errores), 400
    guardada = cotizaciones.guardar(datos, cot['id'] if cot else None, session['usuario'])
    if guardada is None:
        abort(409)
    flash(f"Cotización {guardada['numero']} {'actualizada' if cot else 'creada'}.", 'ok')
    return redirect(url_for('dashboard.cotizacion_detalle', cot_id=guardada['id']))


@dashboard_bp.route('/cotizaciones/nueva', methods=['GET', 'POST'])
@login_requerido
def cotizacion_nueva():
    _exigir('cotizaciones', 'crear')
    if request.method == 'POST':
        return _guardar_cotizacion()
    return _editor(cotizaciones.formulario_nuevo(request.args.get('cliente', '')))


@dashboard_bp.route('/cotizaciones/<cot_id>/editar', methods=['GET', 'POST'])
@login_requerido
def cotizacion_editar(cot_id):
    _exigir('cotizaciones', 'editar')
    cot = _cotizacion(cot_id)
    if not cot['editable']:
        flash('Una cotización aprobada o rechazada no se puede editar. Duplícala para hacer una nueva versión.', 'error')
        return redirect(url_for('dashboard.cotizacion_detalle', cot_id=cot_id))
    if request.method == 'POST':
        return _guardar_cotizacion(cot)
    return _editor(cotizaciones.formulario_desde(cot), cot)


@dashboard_bp.route('/cotizaciones/<cot_id>')
@login_requerido
def cotizacion_detalle(cot_id):
    _exigir('cotizaciones')
    rol = session['rol']
    cot = _cotizacion(cot_id)
    return render_template(
        'dash/cotizacion.html', activo='cotizaciones', cot=cot, estados=cotizaciones.ESTADOS,
        envio=_correo_cotizacion(cot), smtp_listo=correos.configurado(),
        puede_crear=permisos.puede(rol, 'cotizaciones', 'crear'),
        puede_editar=permisos.puede(rol, 'cotizaciones', 'editar'),
        puede_eliminar=permisos.puede(rol, 'cotizaciones', 'eliminar'))


@dashboard_bp.route('/cotizaciones/<cot_id>/pdf')
@login_requerido
def cotizacion_pdf(cot_id):
    _exigir('cotizaciones')
    cot = _cotizacion(cot_id)
    contenido = pdf_cotizacion.generar(cot, EMPRESA)
    # ?descargar=1 baja el archivo; sin él se abre en el navegador
    return send_file(io.BytesIO(contenido), mimetype='application/pdf', download_name=_nombre_pdf(cot),
                     as_attachment=request.args.get('descargar') == '1')


def _nombre_pdf(cot):
    return re.sub(r'[^\w\-]+', '_', f"{cot['numero']}_{cot['cliente']['nombre']}").strip('_')[:80] + '.pdf'


def _correo_cotizacion(cot):
    """Destinatario, asunto y mensaje sugeridos para enviar la cotización."""
    cliente = clientes.obtener_cliente(cot['cliente_id']) if cot.get('cliente_id') else None
    para = cot.get('contacto_correo') or (cliente or {}).get('correo', '')
    saludo = cot.get('contacto') or cot['cliente']['nombre']
    firma = nombre_de(session.get('usuario'))[0]
    mensaje = (f"Hola, {saludo}:\n\n"
               f"Adjunto encontrará la cotización {cot['numero']} «{cot['asunto']}» por un total de "
               f"{formato_pesos(cot['totales']['total'])} (IVA incluido). Es válida hasta el {cot['vence']}.\n\n"
               "Quedamos atentos a sus comentarios o a cualquier ajuste que necesite.\n\n"
               f"Cordialmente,\n{firma}\n{EMPRESA['nombre']}\n{EMPRESA.get('telefono', '')}")
    return {'para': para, 'asunto': f"Cotización {cot['numero']} · {cot['asunto']} · {EMPRESA['nombre']}", 'mensaje': mensaje}


def _lista_correos(texto):
    correos_lista = [c.strip().lower() for c in re.split(r'[,;\s]+', texto or '') if c.strip()]
    malos = [c for c in correos_lista if not usuarios.PATRON_CORREO.match(c)]
    return correos_lista, malos


@dashboard_bp.route('/cotizaciones/<cot_id>/enviar-correo', methods=['POST'])
@login_requerido
def cotizacion_enviar_correo(cot_id):
    """Envía la cotización en PDF por correo al cliente."""
    _exigir('cotizaciones', 'editar')
    cot = _cotizacion(cot_id)
    volver = redirect(url_for('dashboard.cotizacion_detalle', cot_id=cot_id))
    para, malos_para = _lista_correos(request.form.get('para'))
    copia, malos_cc = _lista_correos(request.form.get('cc'))
    asunto = ' '.join(request.form.get('asunto', '').split())[:200]
    mensaje = request.form.get('mensaje', '').strip()[:5000]
    if not para or malos_para or malos_cc or len(para) + len(copia) > 10:
        flash('Revisa los correos: ' + (', '.join(malos_para + malos_cc) if malos_para or malos_cc
                                        else 'escribe al menos un destinatario (máximo 10 en total).'), 'error')
        return volver
    if not asunto or not mensaje:
        flash('Escribe el asunto y el mensaje del correo.', 'error')
        return volver

    pdf = pdf_cotizacion.generar(cot, EMPRESA)
    html = '<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5">' + \
           ''.join(f'<p>{linea}</p>' if linea else '' for linea in
                   (Markup.escape(b).replace('\n', Markup('<br>')) for b in mensaje.split('\n\n'))) + '</div>'
    try:
        canal = correos.enviar(para, asunto, mensaje, html, adjuntos=[(_nombre_pdf(cot), pdf, 'application/pdf')],
                               cc=copia, responder_a=session['usuario'])
    except Exception as error:
        flash(f'No se pudo enviar el correo: {error}. Revisa la configuración SMTP del archivo .env.', 'error')
        return volver

    destino = ', '.join(para) + (f' (copia: {", ".join(copia)})' if copia else '')
    accion = f'Enviada por correo a {destino}' + (' (prueba: quedó en el archivo, sin SMTP)' if canal == 'archivo' else '')
    if request.form.get('marcar_enviada') == '1' and cot['estado'] == 'borrador' and not cot.get('orden_id'):
        cotizaciones.cambiar_estado(cot_id, 'enviada', session['usuario'], accion=accion)
    else:
        cotizaciones.anotar(cot_id, accion, session['usuario'])
    if canal == 'archivo':
        flash('Aún no hay correo configurado (falta SMTP_CLAVE en .env): el envío quedó en '
              'app/data/correos_salientes.log como prueba, con el PDF listado como adjunto.', 'info')
    else:
        flash(f"Cotización {cot['numero']} enviada a {destino} con el PDF adjunto.", 'ok')
    return volver


@dashboard_bp.route('/cotizaciones/<cot_id>/estado', methods=['POST'])
@login_requerido
@almacen.bloqueo()
def cotizacion_estado(cot_id):
    _exigir('cotizaciones', 'editar')
    actual, estado = _cotizacion(cot_id), request.form.get('estado', '')
    volver = redirect(url_for('dashboard.cotizacion_detalle', cot_id=cot_id))
    if estado not in cotizaciones.ESTADOS or estado == 'vencida':
        abort(400)
    orden = ventas.orden_activa_de(cot_id)
    if orden:
        flash(f"Esta cotización ya generó la orden {orden['numero']}. Para cambiarla, anula primero la orden.", 'error')
        return volver
    if estado != 'aprobada':
        cot = cotizaciones.cambiar_estado(cot_id, estado, session['usuario'])
        flash(f"Cotización {cot['numero']}: {cotizaciones.ESTADOS[estado].lower()}.", 'ok')
        return volver

    # Aprobar dispara la orden de compra, la salida de inventario y la factura
    orden, factura, problemas = ventas.aprobar(actual, session['usuario'])
    if problemas:
        flash('No se pudo aprobar: ' + '; '.join(problemas) + '.', 'error')
        return volver
    cotizaciones.cambiar_estado(cot_id, 'aprobada', session['usuario'],
                                extra={'orden_id': orden['id'], 'orden_numero': orden['numero'],
                                       'factura_id': factura['id'], 'factura_numero': factura['numero']},
                                accion=f"Aprobada: se generó la orden {orden['numero']} y la factura {factura['numero']}")
    en_produccion = len(produccion.de_orden(orden['id']))
    flash(f"Cotización aprobada. Se generó la orden {orden['numero']} y se emitió la factura {factura['numero']}."
          + (f" A producción: {en_produccion} {'orden' if en_produccion == 1 else 'órdenes'}." if en_produccion else ''), 'ok')
    return redirect(url_for('dashboard.orden_detalle', orden_id=orden['id']))


@dashboard_bp.route('/cotizaciones/<cot_id>/duplicar', methods=['POST'])
@login_requerido
def cotizacion_duplicar(cot_id):
    _exigir('cotizaciones', 'crear')
    nueva = cotizaciones.duplicar(cot_id, session['usuario'])
    if nueva is None:
        abort(404)
    flash(f"Se creó {nueva['numero']} como copia. Revísala antes de enviarla.", 'ok')
    return redirect(url_for('dashboard.cotizacion_editar', cot_id=nueva['id']))


@dashboard_bp.route('/cotizaciones/<cot_id>/eliminar', methods=['POST'])
@login_requerido
def cotizacion_eliminar(cot_id):
    _exigir('cotizaciones', 'eliminar')
    cot = cotizaciones.eliminar(cot_id)
    flash(f"Cotización {cot['numero']} eliminada." if cot else 'Esa cotización ya no existe.', 'ok' if cot else 'error')
    return redirect(url_for('dashboard.cotizaciones_view'))


# ---------------------------------------------------------------- Proveedores

def _pagina_proveedores(**extra):
    rol = session['rol']
    filtro_tipo = request.args.get('tipo', '')
    filtro_suministra = request.args.get('suministra', '')
    todos = proveedores.listar()
    lista = [p for p in todos if (not filtro_tipo or p['tipo'] == filtro_tipo)
             and (not filtro_suministra or filtro_suministra in p.get('suministra', []))]
    datos = {
        'activo': 'proveedores', 'lista': lista, 'total': len(todos), 'usos': catalogo.usos_de_proveedor(),
        'filtro_tipo': filtro_tipo, 'filtro_suministra': filtro_suministra,
        'tipos': proveedores.TIPOS, 'suministra': proveedores.SUMINISTRA, 'condiciones': proveedores.CONDICIONES_PAGO,
        'puede_crear': permisos.puede(rol, 'proveedores', 'crear'),
        'puede_editar': permisos.puede(rol, 'proveedores', 'editar'),
        'puede_eliminar': permisos.puede(rol, 'proveedores', 'eliminar'),
        'errores': {}, 'formulario': {},
    }
    datos.update(extra)
    return render_template('dash/proveedores.html', **datos)


@dashboard_bp.route('/proveedores')
@login_requerido
def proveedores_view():
    _exigir('proveedores')
    return _pagina_proveedores()


@dashboard_bp.route('/proveedores/guardar', methods=['POST'])
@login_requerido
def proveedores_guardar():
    proveedor_id = request.form.get('id') or None
    _exigir('proveedores', 'editar' if proveedor_id else 'crear')
    datos, errores = proveedores.validar(request.form, proveedor_id)
    if errores:
        return _pagina_proveedores(errores=errores, formulario={**datos, 'id': proveedor_id or ''}), 400
    proveedor = proveedores.guardar(datos, proveedor_id, session['usuario'])
    if proveedor is None:
        abort(404)
    flash(f"Proveedor {proveedor['nombre']} {'actualizado' if proveedor_id else 'creado'}.", 'ok')
    return redirect(url_for('dashboard.proveedores_view'))


@dashboard_bp.route('/proveedores/<proveedor_id>/eliminar', methods=['POST'])
@login_requerido
def proveedores_eliminar(proveedor_id):
    _exigir('proveedores', 'eliminar')
    proveedor, error = proveedores.eliminar(proveedor_id, catalogo.usos_de_proveedor().get(proveedor_id, 0))
    flash(error or f"Proveedor {proveedor['nombre']} eliminado.", 'error' if error else 'ok')
    return redirect(url_for('dashboard.proveedores_view'))


# ---------------------------------------------------------------- Órdenes de compra

@dashboard_bp.route('/ventas')
@login_requerido
def ordenes_view():
    _exigir('ventas')
    filtro = request.args.get('estado', '')
    todas = ventas.listar_ordenes()
    conteo = Counter(o['estado'] for o in todas)
    return render_template('dash/ordenes.html', activo='ventas', lista=[o for o in todas if not filtro or o['estado'] == filtro],
                           filtro=filtro, estados=ventas.ESTADOS_ORDEN, conteo=conteo,
                           pendientes=sum(1 for o in todas for s in o['servicios'] if o['estado'] == 'abierta' and s['estado'] == 'pendiente'))


def _orden(orden_id):
    orden = ventas.obtener_orden(orden_id)
    if orden is None:
        abort(404)
    return orden


@dashboard_bp.route('/ventas/<orden_id>')
@login_requerido
def orden_detalle(orden_id):
    _exigir('ventas')
    rol = session['rol']
    orden = _orden(orden_id)
    return render_template('dash/orden.html', activo='ventas', orden=orden, estados=ventas.ESTADOS_ORDEN,
                           factura=ventas.obtener_factura(orden['factura_id']), produccion_orden=produccion.de_orden(orden_id),
                           puede_editar=permisos.puede(rol, 'ventas', 'editar'),
                           puede_anular=permisos.puede(rol, 'ventas', 'eliminar'))


@dashboard_bp.route('/ventas/<orden_id>/servicio', methods=['POST'])
@login_requerido
def orden_servicio(orden_id):
    _exigir('ventas', 'editar')
    try:
        linea = int(request.form.get('linea', ''))
    except ValueError:
        abort(400)
    if ventas.marcar_servicio(orden_id, linea, request.form.get('hecho') == '1', session['usuario']) is None:
        abort(400)
    return redirect(url_for('dashboard.orden_detalle', orden_id=orden_id))


@dashboard_bp.route('/ventas/<orden_id>/anular', methods=['POST'])
@login_requerido
@almacen.bloqueo()
def orden_anular(orden_id):
    _exigir('ventas', 'eliminar')
    orden, error = ventas.anular(orden_id, session['usuario'], request.form.get('motivo', '').strip()[:200])
    if error:
        flash(error, 'error')
        return redirect(url_for('dashboard.orden_detalle', orden_id=orden_id))
    # La cotización vuelve a «Enviada» para poder corregirla y aprobarla otra vez
    if cotizaciones.obtener(orden['cotizacion_id']):
        cotizaciones.cambiar_estado(orden['cotizacion_id'], 'enviada', session['usuario'],
                                    extra={'orden_id': '', 'orden_numero': '', 'factura_id': '', 'factura_numero': ''},
                                    accion=f"Orden {orden['numero']} anulada; vuelve a enviada")
    flash(f"Orden {orden['numero']} anulada: se devolvieron las existencias, se detuvo la producción y la factura {orden['factura_numero']} quedó anulada.", 'ok')
    return redirect(url_for('dashboard.orden_detalle', orden_id=orden_id))


# ---------------------------------------------------------------- Producción

def _pagina_produccion(**extra):
    rol = session['rol']
    todas = produccion.listar()
    ver = request.args.get('ver', 'tablero')
    datos = {
        'activo': 'produccion', 'ver': ver if ver in ('tablero', 'historial') else 'tablero', 'etapas': produccion.ETAPAS,
        'abiertas': [p for p in todas if p['abierta']],
        'cerradas': sorted((p for p in todas if not p['abierta']), key=lambda p: p['numero'], reverse=True),
        'resumen': produccion.resumen(todas), 'destinos': produccion.DESTINOS, 'nombres_etapa': produccion.NOMBRES_ETAPA,
        'productos_lista': [x for p in catalogo.listar('productos', solo_activos=True) for x in catalogo.expandir(p)],
        'clientes_lista': clientes.listar_clientes(),
        'puede_crear': permisos.puede(rol, 'produccion', 'crear'), 'puede_editar': permisos.puede(rol, 'produccion', 'editar'),
        'errores': {}, 'formulario': {},
    }
    datos.update(extra)
    return render_template('dash/produccion.html', **datos)


@dashboard_bp.route('/produccion')
@login_requerido
def produccion_view():
    _exigir('produccion')
    return _pagina_produccion()


@dashboard_bp.route('/produccion/nueva', methods=['POST'])
@login_requerido
def produccion_nueva():
    _exigir('produccion', 'crear')
    datos, errores = produccion.validar(request.form)
    if errores:
        return _pagina_produccion(errores=errores, formulario=request.form.to_dict()), 400
    orden = produccion.crear(datos, session['usuario'])
    flash(f"Orden de producción {orden['numero']} creada.", 'ok')
    return redirect(url_for('dashboard.produccion_view'))


@dashboard_bp.route('/produccion/<op_id>', methods=['GET', 'POST'])
@login_requerido
def produccion_detalle(op_id):
    _exigir('produccion', 'editar' if request.method == 'POST' else 'ver')
    orden, errores = produccion.obtener(op_id), {}
    if orden is None:
        abort(404)
    if request.method == 'POST':
        _, errores = produccion.actualizar(op_id, request.form, session['usuario'])
        if not errores:
            flash(f"Orden de producción {orden['numero']} actualizada.", 'ok')
            return redirect(url_for('dashboard.produccion_detalle', op_id=op_id))
        orden = {**orden, **{k: request.form.get(k, '') for k in ('entrega', 'responsable', 'notas')}}
    rol = session['rol']
    return render_template('dash/produccion_detalle.html', activo='produccion', op=orden, etapas=produccion.ETAPAS,
                           nombres_etapa=produccion.NOMBRES_ETAPA, destinos=produccion.DESTINOS, errores=errores,
                           puede_editar=permisos.puede(rol, 'produccion', 'editar'),
                           puede_anular=permisos.puede(rol, 'produccion', 'eliminar')), 400 if errores else 200


@dashboard_bp.route('/produccion/<op_id>/mover', methods=['POST'])
@login_requerido
def produccion_mover(op_id):
    _exigir('produccion', 'editar')
    orden, error = produccion.mover(op_id, request.form.get('desde'), request.form.get('hacia'), session['usuario'])
    flash(error or f"{orden['numero']}: {orden['etapa_nombre'].lower()}.", 'error' if error else 'ok')
    if request.form.get('volver') == 'detalle':
        return redirect(url_for('dashboard.produccion_detalle', op_id=op_id))
    return redirect(url_for('dashboard.produccion_view'))


@dashboard_bp.route('/produccion/<op_id>/anular', methods=['POST'])
@login_requerido
def produccion_anular(op_id):
    _exigir('produccion', 'eliminar')
    orden, error = produccion.anular(op_id, session['usuario'], request.form.get('motivo', '').strip()[:200])
    flash(error or f"Orden de producción {orden['numero']} anulada.", 'error' if error else 'ok')
    return redirect(url_for('dashboard.produccion_detalle', op_id=op_id))


# ---------------------------------------------------------------- Facturas

@dashboard_bp.route('/facturas')
@login_requerido
def facturas_view():
    _exigir('facturas')
    filtro = request.args.get('estado', '')
    todas = ventas.listar_facturas()
    return render_template('dash/facturas.html', activo='facturas', filtro=filtro, estados=ventas.ESTADOS_FACTURA,
                           lista=[f for f in todas if not filtro or f['estado_actual'] == filtro],
                           resumen=ventas.resumen_facturas(todas))


def _factura(factura_id):
    factura = ventas.obtener_factura(factura_id)
    if factura is None:
        abort(404)
    return factura


@dashboard_bp.route('/facturas/<factura_id>')
@login_requerido
def factura_detalle(factura_id):
    _exigir('facturas')
    return render_template('dash/factura.html', activo='facturas', factura=_factura(factura_id),
                           medios=ventas.MEDIOS_PAGO, hoy=date.today().isoformat(),
                           puede_pagar=permisos.puede(session['rol'], 'facturas', 'editar'))


@dashboard_bp.route('/facturas/<factura_id>/pdf')
@login_requerido
def factura_pdf(factura_id):
    _exigir('facturas')
    factura = _factura(factura_id)
    nombre = re.sub(r'[^\w\-]+', '_', f"{factura['numero']}_{factura['cliente']['nombre']}").strip('_')[:80]
    contenido = pdf_cotizacion.generar(factura, EMPRESA, tipo='factura')
    return send_file(io.BytesIO(contenido), mimetype='application/pdf', download_name=f'{nombre}.pdf',
                     as_attachment=request.args.get('descargar') == '1')


@dashboard_bp.route('/facturas/<factura_id>/pago', methods=['POST'])
@login_requerido
def factura_pago(factura_id):
    _exigir('facturas', 'editar')
    factura, error = ventas.registrar_pago(factura_id, request.form.get('fecha', ''), request.form.get('medio', ''),
                                           request.form.get('referencia', ''), session['usuario'])
    flash(error or f"Pago de la factura {factura['numero']} registrado.", 'error' if error else 'ok')
    return redirect(url_for('dashboard.factura_detalle', factura_id=factura_id))


# ---------------------------------------------------------------- Movimientos de inventario

@dashboard_bp.route('/productos/entrada', methods=['POST'])
@login_requerido
def productos_entrada():
    """Mercancía que llega: suma al stock del producto y queda en los movimientos."""
    _exigir('productos', 'editar')
    producto_id = request.form.get('producto_id', '')
    producto, errores = ventas.registrar_entrada(producto_id, request.form, session['usuario'])
    if errores:
        return _pagina_catalogo('productos', errores_entrada=errores, entrada=request.form.to_dict()), 400
    flash(f"Entrada registrada: {request.form.get('cantidad')} × {producto['nombre']}. Existencias: {producto['stock']}.", 'ok')
    return redirect(url_for('dashboard.catalogo_view', tipo='productos'))


@dashboard_bp.route('/productos/movimientos')
@login_requerido
def movimientos_view():
    _exigir('productos')
    filtro = request.args.get('producto', '')
    return render_template('dash/movimientos.html', activo='productos', lista=ventas.listar_movimientos(filtro or None),
                           productos=catalogo.listar('productos'), filtro=filtro)


@dashboard_bp.route('/<nombre>')
@login_requerido
def seccion(nombre):
    if nombre not in SECCIONES:
        abort(404)
    if not permisos.puede(session['rol'], nombre, 'ver'):
        abort(403)
    return render_template('dash/seccion.html', activo=nombre, titulo=SECCIONES[nombre])

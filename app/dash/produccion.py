"""Órdenes de producción (OP-AAAA-0001): lo que se está fabricando en el taller.

Hay dos destinos:
  - pedido:      prendas por encargo de un cliente. Se crean solas al aprobar una
                 cotización, o a mano. Al terminar quedan «Entregadas».
  - inventario:  prendas para tener en existencia. Al terminar suman al stock.

Cada orden pasa por las ETAPAS en orden; también puede devolverse si algo se repite.
Se guardan en la tabla produccion.
"""
import re
import uuid
from datetime import date, datetime, timedelta

from nucleo import almacen
from . import catalogo

TABLA = 'produccion'

# (clave, nombre, icono). Para cambiar las etapas del taller basta con editar esta lista
ETAPAS = [
    ('pendiente', 'Por iniciar', 'fa-clipboard-list'),
    ('corte', 'Corte', 'fa-scissors'),
    ('confeccion', 'Confección', 'fa-shirt'),
    ('acabados', 'Acabados', 'fa-wand-magic-sparkles'),
    ('lista', 'Lista para entrega', 'fa-box'),
]
TERMINADA, ANULADA = 'terminada', 'anulada'
CLAVES = [clave for clave, _, _ in ETAPAS]
NOMBRES_ETAPA = {**{clave: nombre for clave, nombre, _ in ETAPAS}, TERMINADA: 'Terminada', ANULADA: 'Anulada'}
DESTINOS = {'pedido': 'Pedido de un cliente', 'inventario': 'Para existencias'}
DIAS_AVISO = 3  # avisar las órdenes que se entregan en estos días


def _ahora():
    return datetime.now().strftime('%Y-%m-%d %H:%M')


def _completar(p):
    """Datos calculados que no se guardan."""
    p['abierta'] = p['etapa'] in CLAVES
    p['etapa_nombre'] = NOMBRES_ETAPA.get(p['etapa'], p['etapa'])
    if p['etapa'] == TERMINADA:
        p['etapa_nombre'] = 'En inventario' if p['destino'] == 'inventario' else 'Entregada'
    dias = (date.fromisoformat(p['entrega']) - date.today()).days if p.get('entrega') else None
    p['atrasada'] = p['abierta'] and dias is not None and dias < 0
    p['proxima'] = p['abierta'] and dias is not None and 0 <= dias <= DIAS_AVISO
    n = CLAVES.index(p['etapa']) if p['abierta'] else None
    p['anterior'] = CLAVES[n - 1] if n else None
    p['siguiente'] = (CLAVES + [TERMINADA])[n + 1] if n is not None else None
    return p


def listar():
    """Primero las que se entregan antes; las que no tienen fecha, al final."""
    return sorted((_completar(p) for p in almacen.leer(TABLA)),
                  key=lambda p: (p.get('entrega') or '9999', p['numero']))


def obtener(op_id):
    return next((p for p in listar() if p['id'] == op_id), None)


def de_orden(orden_id):
    return [p for p in listar() if p.get('orden_id') == orden_id]


def fecha_de_entrega(texto, desde=None):
    """'15 días hábiles después de aprobada' -> fecha ISO. Sin un número de días, ''.
    Los días hábiles son de lunes a viernes (no descuenta festivos)."""
    m = re.search(r'(\d{1,3})\s*d[ií]as?', texto or '', re.I)
    if not m:
        return ''
    fecha, faltan = desde or date.today(), int(m.group(1))
    habiles = re.search(r'h[áa]bil', texto, re.I)
    while faltan > 0:
        fecha += timedelta(days=1)
        if not habiles or fecha.weekday() < 5:
            faltan -= 1
    return fecha.isoformat()


def _agregar(nuevas, usuario, accion):
    with almacen.bloqueo():
        lista = almacen.leer(TABLA)
        prefijo = f'OP-{date.today().year}-'
        numero = max([int(p['numero'][len(prefijo):]) for p in lista if p['numero'].startswith(prefijo)], default=0)
        creadas = []
        for datos in nuevas:
            numero += 1
            creadas.append({'id': uuid.uuid4().hex[:12], 'numero': f'{prefijo}{numero:04d}', 'fecha': date.today().isoformat(),
                            'orden_id': '', 'orden_numero': '', 'responsable': '', 'notas': '', **datos,
                            'etapa': CLAVES[0], 'creado': _ahora(), 'creado_por': usuario,
                            'historial': [{'fecha': _ahora(), 'usuario': usuario, 'accion': accion}]})
        almacen.escribir(TABLA, lista + creadas)
    return [_completar(dict(p)) for p in creadas]


def crear_de_orden(orden, encargos, usuario):
    """Una orden de producción por cada línea por encargo. encargos: [(número de línea, línea)]"""
    if not encargos:
        return []
    entrega = fecha_de_entrega(orden.get('tiempo_entrega'))
    return _agregar([{
        'destino': 'pedido', 'orden_id': orden['id'], 'orden_numero': orden['numero'], 'linea': n,
        'cliente': orden['cliente']['nombre'], 'ref_id': i['ref_id'], 'codigo': i.get('codigo', ''), 'nombre': i['nombre'],
        'detalle': i.get('detalle', ''), 'cantidad': i['cantidad'], 'unidad': i.get('unidad', 'Unidad'), 'entrega': entrega,
    } for n, i in encargos], usuario, f"Creada al aprobar {orden['cotizacion_numero']}")


def _validar_comunes(form, errores):
    datos = {'responsable': ' '.join(str(form.get('responsable', '')).split())[:80],
             'notas': str(form.get('notas', '')).strip()[:1000], 'entrega': str(form.get('entrega', '')).strip()}
    if datos['entrega']:
        try:
            datos['entrega'] = date.fromisoformat(datos['entrega']).isoformat()
        except ValueError:
            errores['entrega'] = 'Fecha no válida.'
    return datos


def validar(form):
    """Orden de producción creada a mano. Devuelve (datos limpios, errores)."""
    errores = {}
    datos = _validar_comunes(form, errores)
    datos.update(destino=form.get('destino', ''), ref_id='', codigo='', unidad='Unidad',
                 cliente=' '.join(str(form.get('cliente', '')).split())[:120],
                 nombre=' '.join(str(form.get('nombre', '')).split())[:160], detalle=str(form.get('detalle', '')).strip()[:1000])
    if datos['destino'] not in DESTINOS:
        errores['destino'] = 'Elige para qué se fabrica.'
    elif datos['destino'] == 'inventario':
        datos['cliente'] = ''
        producto = catalogo.obtener_ref(form.get('ref_id'))
        if producto is None:
            errores['ref_id'] = 'Elige el producto que se va a fabricar.'
        else:
            datos.update(ref_id=producto['id'], codigo=producto['codigo'], nombre=producto['nombre'],
                         unidad=producto.get('unidad', 'Unidad'))
    else:
        if len(datos['nombre']) < 3:
            errores['nombre'] = 'Escribe qué se va a fabricar.'
        if len(datos['cliente']) < 3:
            errores['cliente'] = 'Escribe para qué cliente es.'
    texto = str(form.get('cantidad', '')).strip()
    if re.fullmatch(r'\d{1,6}', texto) and int(texto) > 0:
        datos['cantidad'] = int(texto)
    else:
        errores['cantidad'] = 'Escribe cuántas unidades se van a fabricar (número entero).'
    return datos, errores


def crear(datos, usuario):
    return _agregar([datos], usuario, 'Creada')[0]


def actualizar(op_id, form, usuario):
    """Cambia fecha de entrega, responsable y notas. Devuelve (orden, errores)."""
    errores = {}
    datos = _validar_comunes(form, errores)
    if errores:
        return None, errores
    with almacen.bloqueo():
        lista = almacen.leer(TABLA)
        p = next((p for p in lista if p['id'] == op_id), None)
        if p is None or p['etapa'] not in CLAVES:
            return None, {'general': 'Solo se puede editar una orden de producción abierta.'}
        p.update(datos)
        p['historial'].append({'fecha': _ahora(), 'usuario': usuario, 'accion': 'Datos actualizados'})
        almacen.escribir(TABLA, lista)
    return _completar(dict(p)), {}


@almacen.bloqueo()
def mover(op_id, desde, hacia, usuario):
    """Pasa la orden a la etapa siguiente o la devuelve a la anterior. Devuelve (orden, error).

    'desde' es la etapa que veía quien hizo clic: si otra persona ya la movió, no se mueve
    dos veces (y las prendas no entran dos veces al inventario).
    """
    from . import ventas  # aquí para evitar importaciones circulares
    with almacen.bloqueo():
        lista = almacen.leer(TABLA)
        p = next((p for p in lista if p['id'] == op_id), None)
        if p is None:
            return None, 'Esa orden de producción ya no existe.'
        vista = _completar(dict(p))
        if p['etapa'] != desde or hacia is None or hacia not in (vista['siguiente'], vista['anterior']):
            return None, f"La orden {p['numero']} ya está en «{vista['etapa_nombre']}». Revisa el tablero actualizado."
        if hacia == TERMINADA and p['destino'] == 'inventario':
            problemas = ventas.ingresar_produccion(p, usuario)
            if problemas:
                return None, '; '.join(problemas) + '.'
        p['etapa'] = hacia
        if hacia == TERMINADA:
            p['terminada'] = _ahora()
        vista = _completar(dict(p))
        p['historial'].append({'fecha': _ahora(), 'usuario': usuario, 'accion': f"Pasó a «{vista['etapa_nombre']}»"})
        almacen.escribir(TABLA, lista)
    if p.get('orden_id'):
        ventas.actualizar_avance(p['orden_id'], f"{p['numero']} ({p['nombre']}): {vista['etapa_nombre'].lower()}", usuario)
    return vista, None


def anular(op_id, usuario, motivo=''):
    """Devuelve (orden, error). Las que nacen de una orden de compra se anulan con ella."""
    with almacen.bloqueo():
        lista = almacen.leer(TABLA)
        p = next((p for p in lista if p['id'] == op_id), None)
        if p is None or p['etapa'] not in CLAVES:
            return None, 'Solo se puede anular una orden de producción abierta.'
        if p.get('orden_id'):
            return None, f"Esta producción es de la orden {p['orden_numero']}: anula la orden de compra."
        _anular(p, usuario, motivo)
        almacen.escribir(TABLA, lista)
    return _completar(dict(p)), None


def anular_de_orden(orden_id, usuario):
    with almacen.bloqueo():
        lista = almacen.leer(TABLA)
        for p in lista:
            if p.get('orden_id') == orden_id and p['etapa'] in CLAVES:
                _anular(p, usuario, 'se anuló la orden de compra')
        almacen.escribir(TABLA, lista)


def _anular(p, usuario, motivo):
    p['etapa'] = ANULADA
    p['historial'].append({'fecha': _ahora(), 'usuario': usuario, 'accion': 'Anulada' + (f': {motivo}' if motivo else '')})


def resumen(lista):
    abiertas = [p for p in lista if p['abierta']]
    return {'abiertas': len(abiertas), 'unidades': sum(p['cantidad'] for p in abiertas),
            'atrasadas': [p for p in abiertas if p['atrasada']], 'proximas': [p for p in abiertas if p['proxima']],
            'por_etapa': {clave: sum(1 for p in abiertas if p['etapa'] == clave) for clave in CLAVES}}

"""Roles y permisos de acceso al panel.

Los permisos iniciales están aquí; los que se cambian desde el panel se guardan en la
tabla permisos_rol. El resto del panel usa puede().
"""
from flask import g, has_app_context

from nucleo import almacen, db

# (clave, nombre, descripción)
ROLES = [
    ('superadmin', 'Superadministrador', 'Control total del sistema. Sus permisos no se pueden modificar.'),
    ('admin', 'Administrador', 'Gestiona toda la operación de la empresa.'),
    ('vendedor', 'Ventas', 'Atiende a los clientes, hace cotizaciones y ve las órdenes de compra.'),
    ('produccion', 'Producción', 'Lleva las órdenes del taller por cada etapa, del corte a la entrega.'),
    ('auxiliar', 'Auxiliar de inventario', 'Ingresa al inventario lo que llega y gestiona los proveedores.'),
]
NOMBRES_ROL = {clave: nombre for clave, nombre, _ in ROLES}

ACCIONES = [('ver', 'Ver'), ('crear', 'Crear'), ('editar', 'Editar'), ('eliminar', 'Eliminar')]
TODAS = [clave for clave, _ in ACCIONES]

# (clave, nombre, grupo) — las claves coinciden con las del menú del panel
MODULOS = [
    ('clientes', 'Clientes', 'Comercial'),
    ('cotizaciones', 'Cotizaciones', 'Comercial'),
    ('ventas', 'Órdenes de compra', 'Comercial'),
    ('produccion', 'Producción', 'Taller'),
    ('facturas', 'Facturas', 'Facturación'),
    ('productos', 'Productos', 'Inventario'),
    ('servicios', 'Servicios', 'Inventario'),
    ('proveedores', 'Proveedores', 'Inventario'),
    ('tickets', 'Tickets (GLPI)', 'Soporte'),
    ('usuarios', 'Usuarios', 'Usuarios y accesos'),
    ('roles', 'Roles y permisos', 'Configuración'),
    ('configuracion', 'General', 'Configuración'),
]

VCE = ['ver', 'crear', 'editar']

# Perfiles: superadmin todo (no se configura); admin todo, pero solo consulta los permisos;
# ventas cotiza; producción mueve las órdenes del taller; auxiliar recibe la mercancía
PERMISOS_INICIALES = {
    'admin': {**{m: TODAS for m, _, _ in MODULOS}, 'roles': ['ver']},
    'vendedor': {
        'clientes': VCE, 'cotizaciones': VCE, 'ventas': ['ver'], 'productos': ['ver'], 'servicios': ['ver'],
        'produccion': ['ver'],
    },
    'produccion': {
        'produccion': VCE, 'productos': ['ver'], 'servicios': ['ver'], 'ventas': ['ver', 'editar'],
    },
    'auxiliar': {
        'productos': VCE, 'proveedores': VCE, 'produccion': ['ver'],
    },
}

def cargar():
    """{rol: {módulo: [acciones]}}. Se lee una vez por página."""
    if has_app_context() and 'permisos' in g:
        return g.permisos
    # Un rol o un módulo nuevo que no está en la tabla usa su permiso inicial
    datos = {rol: dict(p) for rol, p in PERMISOS_INICIALES.items()}
    with db.sesion() as cx:
        for f in cx.execute('SELECT rol, modulo, acciones FROM permisos_rol'):
            datos.setdefault(f['rol'], {})[f['modulo']] = f['acciones']
    if has_app_context():
        g.permisos = datos
    return datos


def _guardar(rol, permisos):
    """Una fila por módulo, también los que quedan sin acceso."""
    with almacen.bloqueo() as cx:
        cx.execute('DELETE FROM permisos_rol WHERE rol = %s', (rol,))
        for modulo, _, _ in MODULOS:
            cx.execute('INSERT INTO permisos_rol (rol, modulo, acciones) VALUES (%s, %s, %s)',
                       (rol, modulo, permisos.get(modulo, [])))
    if has_app_context():
        g.pop('permisos', None)


def permisos_de(rol):
    if rol == 'superadmin':
        return {m: list(TODAS) for m, _, _ in MODULOS}
    return cargar().get(rol, {})


def puede(rol, modulo, accion='ver'):
    return accion in permisos_de(rol).get(modulo, [])


def actualizar_rol(rol, permisos):
    if rol == 'superadmin' or rol not in NOMBRES_ROL:
        return
    validos = {m for m, _, _ in MODULOS}
    limpios = {}
    for modulo, acciones in permisos.items():
        acciones = [a for a in TODAS if a in acciones]
        # Crear, editar o eliminar sin poder ver no tiene sentido
        if acciones and 'ver' not in acciones:
            acciones.insert(0, 'ver')
        if modulo in validos and acciones:
            limpios[modulo] = acciones
    _guardar(rol, limpios)


def restablecer_rol(rol):
    if rol in PERMISOS_INICIALES:
        with almacen.bloqueo() as cx:
            cx.execute('DELETE FROM permisos_rol WHERE rol = %s', (rol,))
        if has_app_context():
            g.pop('permisos', None)

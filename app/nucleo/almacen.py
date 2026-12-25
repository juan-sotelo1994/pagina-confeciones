"""Lectura y escritura de los datos del panel en PostgreSQL.

Cada módulo trabaja con listas de diccionarios; aquí se dice en qué tabla y columnas va
cada dato (TABLAS). Las tablas se crean con db/esquema.sql: si agregas un campo, va en
los dos sitios.

    lista = almacen.leer('productos')                # todos los registros
    p = almacen.uno('productos', producto_id)        # uno, o None
    with almacen.bloqueo():                          # leer, cambiar y guardar sin que otro se atraviese
        lista = almacen.leer('productos')
        ...
        almacen.escribir('productos', lista)         # guarda solo lo que cambió

Lo que se hace dentro de bloqueo() se guarda completo o, si algo falla, no se guarda nada.
Las fotos y los contratos en PDF siguen siendo archivos en app/data/ (CARPETA).
"""
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from . import db

CARPETA = Path(__file__).resolve().parent.parent / 'data'
LLAVE_BLOQUEO = 7105712  # número cualquiera, siempre el mismo


# ---------------------------------------------------------------- Tipos de columna
# (valor para la base, valor para el panel). Lo vacío es '' en el panel y NULL en fechas y enlaces

def _de_numero(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


TIPOS = {
    'texto': (lambda v: '' if v is None else str(v), lambda v: v),
    'enlace': (lambda v: v or None, lambda v: v or ''),
    'numero': (lambda v: v or 0, _de_numero),
    'numero_texto': (lambda v: int(v or 0), lambda v: str(_de_numero(v))),   # el IVA del catálogo: '19'
    'posicion': (lambda v: v, lambda v: v),
    'fecha': (lambda v: v or None, lambda v: v.isoformat() if v else ''),
    'momento': (lambda v: v or None, lambda v: v.strftime('%Y-%m-%d %H:%M') if v else ''),
    'si_no': (lambda v: v is None or bool(v), lambda v: v),
    'lista': (lambda v: list(v or []), lambda v: v),
    'json': (lambda v: v or [], lambda v: v),
}


def _columnas(**tipos):
    """_columnas(texto='nombre marca', numero='precio') -> {'nombre': 'texto', ...}"""
    return {nombre: tipo for tipo, nombres in tipos.items() for nombre in nombres.split()}


# ---------------------------------------------------------------- Tablas

AUTOR = _columnas(momento='creado actualizado', texto='creado_por actualizado_por')
HISTORIAL = {'tabla': 'historial_documentos', 'padre': 'documento_id',
             'columnas': _columnas(momento='fecha', texto='usuario accion')}
ITEMS = _columnas(texto='tipo codigo nombre detalle unidad nivel', enlace='ref_id',
                  numero='cantidad precio descuento iva bruto valor_descuento base valor_iva total')
# Un grupo es un diccionario dentro del registro que en la tabla son varias columnas
TOTALES = {f'total_{k}': (k, 'numero') for k in ('bruto', 'descuento', 'base', 'iva', 'productos', 'servicios')}
TOTALES.update(total=('total', 'numero'), total_iva_por_tarifa=('iva_por_tarifa', 'json'))
CLIENTE = {'cliente_id': ('id', 'enlace'), 'cliente_nombre': ('nombre', 'texto'), 'cliente_documento': ('documento', 'texto')}
CONTACTO = 'contacto contacto_correo contacto_telefono'


def _hijos(tabla, padre, columnas):
    return {'tabla': tabla, 'padre': padre, 'columnas': columnas}


TABLAS = {
    'clientes': {'columnas': {**_columnas(
        texto='id tipo_persona nombre tipo_documento documento representante_legal contacto correo telefono relacion '
              'contrato_numero compra_referencia contrato_archivo contrato_nombre',
        fecha='contrato_inicio contrato_fin compra_fecha'), **AUTOR}},
    'proveedores': {'columnas': {**_columnas(
        texto='id nombre nit tipo contacto cargo correo telefono ciudad direccion sitio_web condiciones_pago '
              'tiempo_entrega notas', lista='suministra', si_no='activo'), **AUTOR}},
    'productos': {
        'columnas': {**_columnas(
            texto='id codigo nombre sku categoria modo marca tela unidad web descripcion', enlace='proveedor_id',
            numero='costo precio precio2 precio3 stock stock_minimo', numero_texto='iva', lista='fotos',
            si_no='activo'), **AUTOR},
        'hijos': {'variantes': _hijos('producto_variantes', 'producto_id', _columnas(texto='id talla color', numero='stock'))}},
    'servicios': {'columnas': {**_columnas(
        texto='id codigo nombre categoria unidad descripcion', numero='precio precio2 precio3', numero_texto='iva',
        si_no='activo'), **AUTOR}},
    'cotizaciones': {
        'columnas': {**_columnas(
            texto=f'id numero estado cliente_nombre prospecto_nombre prospecto_documento {CONTACTO} asunto necesidad '
                  'propuesta forma_pago tiempo_entrega garantia notas orden_numero factura_numero',
            fecha='fecha', enlace='cliente_id orden_id factura_id', numero='validez_dias'), **AUTOR},
        'grupos': {'totales': TOTALES},
        'hijos': {'items': _hijos('cotizacion_items', 'cotizacion_id', ITEMS), 'historial': HISTORIAL}},
    'ordenes_compra': {
        'columnas': {**_columnas(
            texto=f'id numero estado cotizacion_numero {CONTACTO} asunto forma_pago tiempo_entrega garantia factura_numero',
            fecha='fecha', enlace='cotizacion_id factura_id'), **AUTOR},
        'grupos': {'cliente': CLIENTE, 'totales': TOTALES},
        'hijos': {'items': _hijos('orden_items', 'orden_id', ITEMS), 'historial': HISTORIAL,
                  'servicios': _hijos('orden_servicios', 'orden_id', _columnas(
                      posicion='linea', texto='nombre detalle unidad estado realizado_por', numero='cantidad',
                      momento='realizado')),
                  # En el panel es un diccionario {referencia: cantidad}
                  'productos_descontados': {**_hijos('orden_inventario', 'orden_id', _columnas(texto='ref_id', numero='cantidad')),
                                            'diccionario': ('ref_id', 'cantidad')}}},
    'facturas': {
        'columnas': {**_columnas(
            texto=f'id numero estado cotizacion_numero orden_numero {CONTACTO} asunto forma_pago',
            fecha='fecha vence', enlace='cotizacion_id orden_id'), **AUTOR},
        'grupos': {'cliente': CLIENTE, 'totales': TOTALES,
                   'pago': {'pago_fecha': ('fecha', 'fecha'), 'pago_medio': ('medio', 'texto'),
                            'pago_referencia': ('referencia', 'texto'), 'pago_usuario': ('usuario', 'texto')}},
        'hijos': {'items': _hijos('factura_items', 'factura_id', ITEMS), 'historial': HISTORIAL}},
    'produccion': {
        'columnas': {**_columnas(
            texto='id numero orden_numero destino cliente codigo nombre detalle unidad etapa responsable notas',
            fecha='fecha entrega', enlace='orden_id ref_id', numero='cantidad', posicion='linea', momento='terminada'), **AUTOR},
        'hijos': {'historial': HISTORIAL}},
    'movimientos_inventario': {'columnas': _columnas(
        texto='id codigo nombre motivo referencia usuario', enlace='producto_id', numero='cantidad stock', momento='fecha'),
        'orden': 'n'},
}


# ---------------------------------------------------------------- Del panel a la base

def _convertir(valores, columnas, donde):
    sobran = set(valores) - set(columnas)
    if sobran:
        # Mejor un error claro que perder un dato en silencio
        raise KeyError(f"{donde}: campos sin columna en la base: {', '.join(sorted(sobran))}")
    return [TIPOS[tipo][0](valores.get(nombre)) for nombre, tipo in columnas.items()]


def _desarmar(nombre, registro):
    """registro -> (valores de la fila, {hijo: [valores de cada fila]})"""
    cfg = TABLAS[nombre]
    grupos, hijos = cfg.get('grupos', {}), cfg.get('hijos', {})
    simples = {k: v for k, v in registro.items() if k not in grupos and k not in hijos}
    fila = _convertir(simples, cfg['columnas'], nombre)
    for grupo, columnas in grupos.items():
        valores = {k: v for k, v in (registro.get(grupo) or {}).items() if (grupo, k) != ('cliente', 'registrado')}
        fila += _convertir(valores, dict(columnas.values()), f'{nombre}.{grupo}')
    filas_hijos = {}
    for hijo, h in hijos.items():
        datos = registro.get(hijo) or []
        if 'diccionario' in h:
            datos = [dict(zip(h['diccionario'], par)) for par in datos.items()]
        filas_hijos[hijo] = [_convertir(d, h['columnas'], f'{nombre}.{hijo}') for d in datos]
    return fila, filas_hijos


def _nombres(nombre):
    cfg = TABLAS[nombre]
    return list(cfg['columnas']) + [c for g in cfg.get('grupos', {}).values() for c in g]


def _para_sql(valores, tipos):
    return [Jsonb(v) if t == 'json' else v for v, t in zip(valores, tipos)]


def _guardar_uno(cx, nombre, fila, hijos):
    cfg, columnas = TABLAS[nombre], _nombres(nombre)
    tipos = list(cfg['columnas'].values()) + [t for g in cfg.get('grupos', {}).values() for _, t in g.values()]
    cx.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (id) DO UPDATE SET {}').format(
        sql.Identifier(nombre), sql.SQL(', ').join(map(sql.Identifier, columnas)),
        sql.SQL(', ').join([sql.Placeholder()] * len(columnas)),
        sql.SQL(', ').join(sql.SQL('{0} = EXCLUDED.{0}').format(sql.Identifier(c)) for c in columnas if c != 'id')),
        _para_sql(fila, tipos))
    registro_id = fila[columnas.index('id')]
    for hijo, filas in hijos.items():
        h = cfg['hijos'][hijo]
        _borrar_hijos(cx, nombre, h, [registro_id])
        extra = {'documento': nombre} if h is HISTORIAL else {}
        nombres = [h['padre'], 'posicion', *extra, *h['columnas']]
        if filas:
            with cx.cursor() as cursor:
                cursor.executemany(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(
                    sql.Identifier(h['tabla']), sql.SQL(', ').join(map(sql.Identifier, nombres)),
                    sql.SQL(', ').join([sql.Placeholder()] * len(nombres))),
                    [[registro_id, n, *extra.values(), *f] for n, f in enumerate(filas)])


def _borrar_hijos(cx, nombre, h, ids):
    cx.execute(sql.SQL('DELETE FROM {} WHERE {} = ANY(%s)' + (' AND documento = %s' if h is HISTORIAL else '')).format(
        sql.Identifier(h['tabla']), sql.Identifier(h['padre'])), [ids] + ([nombre] if h is HISTORIAL else []))


# ---------------------------------------------------------------- De la base al panel

def _consultar(cx, nombre, ids=None):
    cfg = TABLAS[nombre]
    donde = sql.SQL('' if ids is None else ' WHERE id = ANY(%s)')
    filas = cx.execute(sql.SQL('SELECT * FROM {}{} ORDER BY {}').format(
        sql.Identifier(nombre), donde, sql.Identifier(cfg.get('orden', 'id'))), None if ids is None else [ids]).fetchall()
    registros = {}
    for f in filas:
        r = {c: TIPOS[t][1](f[c]) for c, t in cfg['columnas'].items()}
        for grupo, columnas in cfg.get('grupos', {}).items():
            r[grupo] = {clave: TIPOS[t][1](f[c]) for c, (clave, t) in columnas.items()}
        if 'cliente' in cfg.get('grupos', {}):
            r['cliente']['registrado'] = bool(r['cliente']['id'])
        if 'pago' in r and not r['pago']['fecha']:
            r['pago'] = None
        for hijo, h in cfg.get('hijos', {}).items():
            r[hijo] = {} if 'diccionario' in h else []
        registros[f['id']] = r
    if not registros:
        return []
    for hijo, h in cfg.get('hijos', {}).items():
        es_historial = h is HISTORIAL
        for f in cx.execute(sql.SQL('SELECT * FROM {0} WHERE {1} = ANY(%s)' + (' AND documento = %s' if es_historial else '')
                                    + ' ORDER BY {1}, posicion').format(sql.Identifier(h['tabla']), sql.Identifier(h['padre'])),
                            [list(registros)] + ([nombre] if es_historial else [])):
            d = {c: TIPOS[t][1](f[c]) for c, t in h['columnas'].items()}
            destino = registros[f[h['padre']]][hijo]
            if 'diccionario' in h:
                clave, valor = h['diccionario']
                destino[d[clave]] = d[valor]
            else:
                destino.append(d)
    return list(registros.values())


# ---------------------------------------------------------------- Lo que usan los módulos

@contextmanager
def bloqueo():
    """Una sola persona a la vez cambia los datos, y los cambios se guardan todos o ninguno.
    Se puede usar dentro de otro bloqueo() y como decorador: @almacen.bloqueo()"""
    with db.sesion() as cx, cx.transaction():
        cx.execute('SELECT pg_advisory_xact_lock(%s)', (LLAVE_BLOQUEO,))
        yield cx


def leer(nombre):
    with db.sesion() as cx, cx.transaction():
        return _consultar(cx, nombre)


def uno(nombre, registro_id):
    with db.sesion() as cx, cx.transaction():
        return next(iter(_consultar(cx, nombre, [str(registro_id or '')])), None)


def escribir(nombre, registros):
    """Deja la tabla igual a la lista: agrega lo nuevo, actualiza lo que cambió y borra lo que ya no está."""
    with bloqueo() as cx:
        antes = {r['id']: _desarmar(nombre, r) for r in _consultar(cx, nombre)}
        ahora = {r['id']: _desarmar(nombre, r) for r in registros}
        borrados = [i for i in antes if i not in ahora]
        if borrados:
            for h in TABLAS[nombre].get('hijos', {}).values():
                _borrar_hijos(cx, nombre, h, borrados)
            cx.execute(sql.SQL('DELETE FROM {} WHERE id = ANY(%s)').format(sql.Identifier(nombre)), [borrados])
        for i, (fila, hijos) in ahora.items():
            if antes.get(i) != (fila, hijos):
                _guardar_uno(cx, nombre, fila, hijos)


def agregar(nombre, registros):
    """Agrega registros nuevos sin leer los que ya hay."""
    with bloqueo() as cx:
        for r in registros:
            _guardar_uno(cx, nombre, *_desarmar(nombre, r))

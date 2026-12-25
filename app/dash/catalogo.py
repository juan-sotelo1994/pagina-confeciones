"""Catálogos: productos (prendas, telas e insumos) y servicios.

Los dos comparten la misma lógica; cada uno se describe en CATALOGOS: campos del
formulario y prefijo del código. Se guardan en las tablas productos (con producto_variantes) y servicios.

Un producto puede tener variantes por talla y color, cada una con sus existencias:
    'variantes': [{'id': 'a1b2c3', 'talla': 'M', 'color': 'Azul', 'stock': 5}, ...]
Con variantes, 'stock' es siempre la suma de todas. En cotizaciones, órdenes y producción
una variante se identifica con la referencia «producto~variante» (ver partir_ref).
"""
import json
import math
import re
import unicodedata
import uuid
from datetime import datetime

from nucleo import almacen, db

IVAS = ['19', '5', '0']

# Precios de venta de un producto, de mayor a menor, para negociar en la cotización
NIVELES_PRECIO = [('precio', 'Lista'), ('precio2', 'Preferencial'), ('precio3', 'Mínimo')]

# Cómo se vende: lo que hay en existencia se descuenta; lo que es por encargo se manda a producción
CON_EXISTENCIAS, POR_ENCARGO = 'Con existencias', 'Por encargo'
# Qué se ve en el catálogo del sitio público
NO_PUBLICAR, CON_PRECIO, SIN_PRECIO = 'No publicar', 'Publicar con precio', 'Publicar sin precio'

MAXIMO_VARIANTES = 100

# (nombre, etiqueta, tipo, opciones, obligatorio, ayuda)
CATALOGOS = {
    'productos': {
        'titulo': 'Productos', 'singular': 'producto', 'icono': 'fa-box-open',
        'prefijo': 'PROD', 'grupo': 'Inventario', 'tipo_item': 'producto',
        'campos': [
            ('nombre', 'Nombre', 'text', None, True, ''),
            ('codigo', 'Código interno', 'auto', None, False, 'Se asigna solo y no se repite.'),
            ('sku', 'Referencia propia o del proveedor', 'text', None, False, 'El código del molde o el del proveedor.'),
            ('categoria', 'Categoría', 'select', ['Camisas', 'Camisetas', 'Pantalones', 'Chaquetas', 'Sudaderas',
                                                  'Vestidos y faldas', 'Uniformes', 'Ropa de trabajo', 'Accesorios',
                                                  'Telas e insumos', 'Otros'], True, ''),
            ('modo', 'Cómo se vende', 'select', [CON_EXISTENCIAS, POR_ENCARGO], True,
             'Por encargo: al aprobar la cotización se crea la orden de producción.'),
            ('marca', 'Marca', 'text', None, False, ''),
            ('tela', 'Tela o material', 'text', None, False, 'Se muestra en el sitio web. Ejemplo: Algodón 100 %.'),
            ('unidad', 'Unidad', 'select', ['Unidad', 'Par', 'Conjunto', 'Docena', 'Metro', 'Rollo'], True, ''),
            ('web', 'Sitio web', 'select', [NO_PUBLICAR, CON_PRECIO, SIN_PRECIO], True,
             'El precio se muestra con IVA incluido.'),
            ('descripcion', 'Descripción', 'textarea', None, False, 'Aparece en la cotización y en el sitio web.'),
            # Costo: lo que nos cuesta. Precios: lo que le cobramos al cliente
            ('proveedor_id', 'Proveedor', 'proveedor', None, False, 'Si se compra ya hecho o es un insumo.'),
            ('costo', 'Costo (sin IVA)', 'money', None, False, 'Lo que cuesta comprarlo o fabricarlo. No se muestra al cliente.'),
            ('precio', 'Precio 1 · Lista (sin IVA)', 'money', None, True, 'El precio normal al público.'),
            ('precio2', 'Precio 2 · Preferencial (sin IVA)', 'money', None, False, 'Clientes frecuentes o por volumen. Vacío = igual al de lista.'),
            ('precio3', 'Precio 3 · Mínimo (sin IVA)', 'money', None, False, 'El piso de negociación. Vacío = igual al preferencial.'),
            ('iva', 'IVA', 'iva', IVAS, True, ''),
            ('stock', 'Stock disponible', 'int', None, False, 'Si el producto tiene tallas o colores, se suma solo.'),
            ('stock_minimo', 'Stock mínimo', 'int', None, False, 'Por debajo de este número se marca en rojo.'),
        ],
    },
    'servicios': {
        'titulo': 'Servicios', 'singular': 'servicio', 'icono': 'fa-layer-group',
        'prefijo': 'SER', 'grupo': 'Inventario', 'tipo_item': 'servicio',
        'campos': [
            ('codigo', 'Código interno', 'auto', None, False, 'Se asigna solo y no se repite.'),
            ('nombre', 'Nombre', 'text', None, True, ''),
            ('categoria', 'Categoría', 'select', ['Confección a medida', 'Arreglos y ajustes', 'Bordado', 'Estampado',
                                                  'Diseño y patronaje', 'Corte', 'Otros'], True, ''),
            ('unidad', 'Se cobra por', 'select', ['Servicio', 'Prenda', 'Hora', 'Metro'], True, ''),
            ('descripcion', 'Descripción y alcance', 'textarea', None, False, 'Aparece en la cotización debajo del nombre.'),
            # Tres precios para negociar, igual que en productos
            ('precio', 'Precio 1 · Lista (sin IVA)', 'money', None, True, 'El precio normal al público.'),
            ('precio2', 'Precio 2 · Preferencial (sin IVA)', 'money', None, False, 'Clientes frecuentes o por volumen. Vacío = igual al de lista.'),
            ('precio3', 'Precio 3 · Mínimo (sin IVA)', 'money', None, False, 'El piso de negociación. Vacío = igual al preferencial.'),
            ('iva', 'IVA', 'iva', IVAS, True, ''),
        ],
    },
}


def _numero(texto, entero=False):
    # Acepta "1.250.000", "1250000" o "1250000,50"
    limpio = str(texto or '').strip().replace('$', '').replace(' ', '')
    if not limpio:
        return 0
    if re.fullmatch(r'\d{1,3}(\.\d{3})+(,\d+)?', limpio):
        limpio = limpio.replace('.', '')
    limpio = limpio.replace(',', '.')
    valor = float(limpio)
    if not math.isfinite(valor):
        raise ValueError('número no válido')
    return int(valor) if entero else round(valor, 2)


def listar(tipo, solo_activos=False):
    lista = almacen.leer(tipo)
    if solo_activos:
        lista = [x for x in lista if x.get('activo', True)]
    return sorted(lista, key=lambda x: (x.get('categoria', ''), x['nombre'].lower()))


def obtener(tipo, item_id):
    return almacen.uno(tipo, item_id)


def validar(tipo, form, item_id=None):
    """Devuelve (datos limpios, errores)."""
    datos, errores = {}, {}
    for nombre, etiqueta, clase, opciones, obligatorio, _ in CATALOGOS[tipo]['campos']:
        if clase == 'auto':
            continue  # lo pone guardar(); no se puede escribir desde el formulario
        valor = str(form.get(nombre, '')).strip()
        if clase in ('money', 'int'):
            try:
                numero = _numero(valor, entero=(clase == 'int'))
                if numero < 0:
                    raise ValueError
                datos[nombre] = numero
            except ValueError:
                errores[nombre] = 'Escribe un número válido.'
            if obligatorio and not valor:
                errores[nombre] = f'{etiqueta} es obligatorio.'
            continue
        if clase == 'proveedor' and valor:
            from . import proveedores  # aquí para evitar importaciones circulares
            if proveedores.obtener(valor) is None:
                errores[nombre] = 'Ese proveedor ya no existe.'
        if clase in ('select', 'iva') and valor and valor not in opciones:
            errores[nombre] = 'Elige una opción de la lista.'
        if obligatorio and not valor:
            errores[nombre] = f'{etiqueta} es obligatorio.'
        datos[nombre] = valor[:1000 if clase == 'textarea' else 120]
    datos['activo'] = form.get('activo', '1') == '1'

    if 'sku' in datos:
        datos['sku'] = datos['sku'].upper()[:40]
    if tipo == 'productos':
        _validar_variantes(datos, errores, form.get('variantes_json'), item_id)
    _validar_precios(datos, errores)
    return datos, errores


def _validar_precios(datos, errores):
    # Los tres precios van de mayor a menor y ninguno por debajo del costo
    lista, pref, minimo, costo = (datos.get(k) or 0 for k in ('precio', 'precio2', 'precio3', 'costo'))
    if pref and lista and pref > lista:
        errores['precio2'] = 'No puede ser mayor que el precio de lista.'
    if minimo and minimo > (pref or lista):
        errores['precio3'] = 'No puede ser mayor que el precio preferencial.'
    if costo:
        for campo, valor in (('precio', lista), ('precio2', pref), ('precio3', minimo)):
            if valor and valor < costo and campo not in errores:
                errores[campo] = 'Queda por debajo del costo.'


def _precios_distintos(producto):
    vistos, resultado = set(), []
    for nivel, etiqueta, valor in precios_de(producto):
        if valor not in vistos:
            vistos.add(valor)
            resultado.append({'nivel': nivel, 'etiqueta': etiqueta, 'valor': valor})
    return resultado


def precios_de(producto):
    """[(nivel, etiqueta, valor)] con los vacíos llenados por el nivel anterior."""
    resultado, anterior = [], 0
    for campo, etiqueta in NIVELES_PRECIO:
        valor = producto.get(campo) or anterior
        resultado.append((campo, etiqueta, valor))
        anterior = valor
    return resultado


# ---------------------------------------------------------------- Variantes (talla y color)

def _validar_variantes(datos, errores, texto, item_id):
    """Lee las variantes del formulario (JSON) y deja 'stock' como la suma de sus existencias."""
    try:
        crudas = json.loads(texto or '[]')
    except ValueError:
        crudas = None
    if not isinstance(crudas, list) or any(not isinstance(v, dict) for v in crudas):
        errores['variantes'] = 'No se pudieron leer las tallas y colores. Vuelve a escribirlos.'
        return
    # Solo se conservan los id que ya eran de este producto; las filas nuevas reciben uno
    actuales = {v['id'] for v in ((obtener('productos', item_id) or {}).get('variantes') or [])} if item_id else set()
    variantes, vistas = [], set()
    for v in crudas:
        talla, color = (' '.join(str(v.get(k) or '').split())[:30] for k in ('talla', 'color'))
        stock_texto = str(v.get('stock') if v.get('stock') is not None else '').strip()
        if not talla and not color and stock_texto in ('', '0'):
            continue  # fila vacía
        if not talla and not color:
            errores['variantes'] = 'Cada fila necesita talla, color o los dos.'
            return
        clave = (talla.lower(), color.lower())
        if clave in vistas:
            errores['variantes'] = f"La combinación {nombre_variante({'talla': talla, 'color': color})} está repetida."
            return
        vistas.add(clave)
        if stock_texto and not re.fullmatch(r'\d{1,6}', stock_texto):
            errores['variantes'] = 'Las existencias deben ser números enteros, sin negativos.'
            return
        variante_id = v.get('id') if v.get('id') in actuales else uuid.uuid4().hex[:6]
        actuales.discard(variante_id)
        variantes.append({'id': variante_id, 'talla': talla, 'color': color, 'stock': int(stock_texto or 0)})
    if len(variantes) > MAXIMO_VARIANTES:
        errores['variantes'] = f'Máximo {MAXIMO_VARIANTES} combinaciones de talla y color.'
        return
    datos['variantes'] = variantes
    if variantes:
        datos['stock'] = sum(v['stock'] for v in variantes)
        errores.pop('stock', None)


def nombre_variante(v):
    """'Talla M · Azul'"""
    return ' · '.join(x for x in (f"Talla {v['talla']}" if v.get('talla') else '', v.get('color', '')) if x)


def partir_ref(ref):
    """'producto~variante' -> (producto_id, variante_id). Sin variante, el segundo es ''."""
    producto_id, _, variante_id = str(ref or '').partition('~')
    return producto_id, variante_id


def _codigo_variante(producto, v):
    limpio = lambda s: re.sub(r'[^A-Z0-9]+', '', unicodedata.normalize('NFKD', s.upper()).encode('ascii', 'ignore').decode())
    return '-'.join([producto['codigo']] + [p for p in (limpio(v.get('talla', '')), limpio(v.get('color', ''))) if p])[:30]


def expandir(producto):
    """Lo que se puede cotizar o producir de un producto: una entrada por variante, o él mismo si no tiene."""
    if not producto.get('variantes'):
        return [producto]
    return [{**producto, 'id': f"{producto['id']}~{v['id']}", 'nombre': f"{producto['nombre']} · {nombre_variante(v)}",
             'codigo': _codigo_variante(producto, v), 'stock': v['stock']} for v in producto['variantes']]


def obtener_ref(ref):
    """El producto o la variante de una referencia, en el formato de expandir(). None si ya no existe."""
    producto = obtener('productos', partir_ref(ref)[0])
    return next((x for x in expandir(producto) if x['id'] == ref), None) if producto else None


def existencias(producto):
    """{referencia: stock} de un producto. Sirve para saber qué cambió al editarlo."""
    return {x['id']: x.get('stock') or 0 for x in expandir(producto)} if producto else {}


def mover_inventario(cambios, revisar=True):
    """Aplica de una sola vez varios cambios de stock.

    cambios: {referencia: cantidad a sumar (negativa para descontar)}
    Si revisar=True y falta stock o la talla ya no existe, no cambia nada y devuelve la lista
    de problemas. Si todo sale bien devuelve ([], stock final por referencia).
    """
    with almacen.bloqueo():
        lista = almacen.leer('productos')
        por_id = {x['id']: x for x in lista}
        destinos, problemas = {}, []
        for ref, delta in cambios.items():
            producto_id, variante_id = partir_ref(ref)
            p = por_id.get(producto_id)
            variantes = (p or {}).get('variantes') or []
            v = next((v for v in variantes if v['id'] == variante_id), None)
            if p is None or bool(variante_id) != bool(variantes) or (variante_id and v is None):
                problemas.append(f"{p['nombre']}: esa talla o color ya no está en el catálogo" if p else 'Un producto de la lista ya no está en el catálogo')
                continue
            destino = v or p
            actual = destino.get('stock') or 0
            if delta < 0 and actual + delta < 0:
                nombre = f"{p['nombre']} · {nombre_variante(v)}" if v else p['nombre']
                problemas.append(f'{nombre}: se necesitan {abs(delta):g} y hay {actual:g} en existencia')
            destinos[ref] = (p, destino, delta)
        if revisar and problemas:
            return problemas, {}
        stock_final = {}
        for ref, (p, destino, delta) in destinos.items():
            nuevo = (destino.get('stock') or 0) + delta
            # El stock se guarda entero cuando no hay fracción (5 y no 5.0)
            destino['stock'] = int(nuevo) if float(nuevo).is_integer() else round(nuevo, 2)
            stock_final[ref] = destino['stock']
            if destino is not p:
                p['stock'] = sum(v['stock'] for v in p['variantes'])
        if stock_final:
            almacen.escribir('productos', lista)
    return [], stock_final


def usos_de_proveedor():
    """{proveedor_id: cantidad de productos que tienen ese proveedor}"""
    usos = {}
    for x in almacen.leer('productos'):
        if x.get('proveedor_id'):
            usos[x['proveedor_id']] = usos.get(x['proveedor_id'], 0) + 1
    return usos


def publicados():
    """Productos activos que se muestran en el sitio público."""
    return [x for x in listar('productos', solo_activos=True) if x.get('web', NO_PUBLICAR) != NO_PUBLICAR]


# ---------------------------------------------------------------- Código interno (PROD-001, SER-001)

def _formato_codigo(prefijo, numero):
    return f'{prefijo}-{numero:03d}'  # PROD-001 … PROD-999, PROD-1000…


def _siguiente_codigo(tipo, lista, reservar=False):
    """El próximo código interno. Con reservar=True lo marca como usado (se llama dentro de bloqueo)."""
    prefijo = CATALOGOS[tipo]['prefijo']
    usados = [int(m.group(1)) for x in lista if (m := re.fullmatch(rf'{prefijo}-(\d+)', x.get('codigo', '')))]
    # El último entregado se recuerda aparte: un código no se reutiliza aunque se borre el producto
    with db.sesion() as cx:
        fila = cx.execute('SELECT ultimo FROM consecutivos WHERE catalogo = %s', (tipo,)).fetchone()
        numero = max([fila['ultimo'] if fila else 0] + usados) + 1
        if reservar:
            cx.execute('INSERT INTO consecutivos (catalogo, ultimo) VALUES (%s, %s) '
                       'ON CONFLICT (catalogo) DO UPDATE SET ultimo = EXCLUDED.ultimo', (tipo, numero))
    return _formato_codigo(prefijo, numero)


def siguiente_codigo(tipo):
    """Para mostrar en el formulario de «Nuevo» el código que va a recibir."""
    return _siguiente_codigo(tipo, almacen.leer(tipo))


def guardar(tipo, datos, item_id=None, usuario=''):
    ahora = datetime.now().strftime('%Y-%m-%d %H:%M')
    with almacen.bloqueo():
        lista = almacen.leer(tipo)
        datos.pop('codigo', None)  # el código interno nunca cambia después de creado
        if not item_id:
            datos['codigo'] = _siguiente_codigo(tipo, lista, reservar=True)
        if item_id:
            item = next((x for x in lista if x['id'] == item_id), None)
            if item is None:
                return None
            item.update(datos, actualizado=ahora, actualizado_por=usuario)
        else:
            item = {'id': uuid.uuid4().hex[:12], **datos, 'creado': ahora, 'creado_por': usuario}
            lista.append(item)
        almacen.escribir(tipo, lista)
    return item


def eliminar(tipo, item_id):
    with almacen.bloqueo():
        lista = almacen.leer(tipo)
        item = next((x for x in lista if x['id'] == item_id), None)
        if item:
            almacen.escribir(tipo, [x for x in lista if x['id'] != item_id])
    return item


def para_cotizar():
    """Productos (uno por talla y color) y servicios, en el formato del editor de cotizaciones."""
    resultado = []
    for tipo, cfg in CATALOGOS.items():
        for registro in listar(tipo, solo_activos=True):
            for x in expandir(registro):
                resultado.append({
                    'tipo': cfg['tipo_item'], 'id': x['id'], 'codigo': x['codigo'], 'nombre': x['nombre'],
                    'detalle': x.get('descripcion', ''), 'unidad': x.get('unidad', ''), 'precio': x.get('precio', 0),
                    'iva': float(x.get('iva') or 0), 'categoria': x.get('categoria', ''),
                    # Lo que es por encargo no depende de las existencias
                    'stock': x.get('stock') if tipo == 'productos' and x.get('modo') != POR_ENCARGO else None,
                    # Los tres precios para elegir en el editor (sin repetir los que no están definidos)
                    'precios': _precios_distintos(x),
                })
    return resultado


def por_tipo_item():
    """{'producto': {referencia: registro}, 'servicio': {...}}"""
    return {cfg['tipo_item']: {x['id']: x for registro in listar(t) for x in expandir(registro)}
            for t, cfg in CATALOGOS.items()}

"""Clientes: empresas y personas, con su contacto y su relación con el taller.

Se guardan en la tabla clientes; los contratos en PDF, en app/data/contratos/.
"""
import re
import uuid
from datetime import date, datetime

from nucleo import almacen

TABLA = 'clientes'
CARPETA_CONTRATOS = almacen.CARPETA / 'contratos'
TAMANO_CONTRATO = 10 * 1024 * 1024  # 10 MB

TIPOS_PERSONA = {'juridica': 'Empresa', 'natural': 'Persona natural'}
TIPOS_DOCUMENTO = {'NIT': 'NIT', 'CC': 'Cédula de ciudadanía', 'CE': 'Cédula de extranjería', 'PA': 'Pasaporte'}
RELACIONES = {'contrato': 'Contrato', 'compra': 'Compra', 'ocasional': 'Ocasional'}

PATRON_NIT = re.compile(r'^\d{6,10}(-\d)?$')       # 900123456 o 900123456-7 (sin puntos)
PATRONES_DOCUMENTO = {
    'NIT': PATRON_NIT,
    'CC': re.compile(r'^\d{5,10}$'),
    'CE': re.compile(r'^[A-Za-z0-9]{5,12}$'),
    'PA': re.compile(r'^[A-Za-z0-9]{5,15}$'),
}
PATRON_CORREO = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def _ahora():
    return datetime.now().strftime('%Y-%m-%d %H:%M')


def normalizar_nit(nit):
    # Se guarda sin puntos ni espacios: 900.123.456-7 -> 900123456-7
    return re.sub(r'[.\s]', '', str(nit or ''))


# ---------------------------------------------------------------- clientes

def listar_clientes():
    return sorted(almacen.leer(TABLA), key=lambda c: c['nombre'].lower())


def obtener_cliente(cliente_id):
    return almacen.uno(TABLA, cliente_id)


def documento_de(cliente):
    """'NIT 900123456-7' o 'CC 1020304050' (también para clientes guardados con el formato anterior)."""
    return f"{cliente.get('tipo_documento') or 'NIT'} {cliente.get('documento') or cliente.get('nit', '')}".strip()


def validar_cliente(datos, cliente_id=None):
    errores = {}
    juridica = datos['tipo_persona'] == 'juridica'
    if datos['tipo_persona'] not in TIPOS_PERSONA:
        errores['tipo_persona'] = 'Elige si es empresa o persona natural.'
    if len(datos['nombre'].strip()) < 3:
        errores['nombre'] = 'Escribe la razón social.' if juridica else 'Escribe el nombre completo.'

    # Documento: las empresas siempre se identifican con NIT
    tipo_doc = 'NIT' if juridica else datos['tipo_documento']
    documento = normalizar_nit(datos['documento'])
    if tipo_doc not in TIPOS_DOCUMENTO:
        errores['tipo_documento'] = 'Elige el tipo de documento.'
    elif not PATRONES_DOCUMENTO[tipo_doc].match(documento):
        errores['documento'] = 'NIT no válido. Ejemplo: 900.123.456-7' if tipo_doc == 'NIT' else 'Número de documento no válido.'
    elif any(documento_de(c) == f'{tipo_doc} {documento}' and c['id'] != cliente_id
             for c in almacen.leer(TABLA)):
        errores['documento'] = 'Ya existe un cliente con ese documento.'

    if juridica:
        if len(datos['representante_legal'].strip()) < 3:
            errores['representante_legal'] = 'Escribe el nombre del representante legal.'
        if len(datos['contacto'].strip()) < 3:
            errores['contacto'] = 'Escribe el nombre de la persona de contacto.'
    if datos['correo'].strip() and not PATRON_CORREO.match(datos['correo'].strip()):
        errores['correo'] = 'Correo no válido.'

    for campo in ('contrato_inicio', 'contrato_fin', 'compra_fecha'):
        if datos[campo].strip():
            try:
                date.fromisoformat(datos[campo].strip())
            except ValueError:
                errores[campo] = 'Fecha no válida.'

    if datos['relacion'] not in RELACIONES:
        errores['relacion'] = 'Elige el tipo de relación con el cliente.'
    elif datos['relacion'] == 'contrato':
        if not datos['contrato_numero'].strip():
            errores['contrato_numero'] = 'Escribe el número del contrato.'
        if datos['contrato_inicio'] and datos['contrato_fin'] and datos['contrato_fin'] < datos['contrato_inicio']:
            errores['contrato_fin'] = 'La fecha de fin es anterior al inicio.'
    elif datos['relacion'] == 'compra' and not datos['compra_referencia'].strip():
        errores['compra_referencia'] = 'Escribe el número de factura u orden de compra.'
    return errores


def validar_contrato(archivo):
    """Revisa el PDF subido. Devuelve (contenido, error)."""
    if not archivo or not archivo.filename:
        return None, None
    if not archivo.filename.lower().endswith('.pdf'):
        return None, 'El contrato debe ser un archivo PDF.'
    contenido = archivo.read(TAMANO_CONTRATO + 1)
    if len(contenido) > TAMANO_CONTRATO:
        return None, 'El PDF supera los 10 MB.'
    if not contenido.startswith(b'%PDF'):
        return None, 'El archivo no parece un PDF válido.'
    return contenido, None


def _guardar_contrato(cliente_id, contenido):
    CARPETA_CONTRATOS.mkdir(parents=True, exist_ok=True)
    nombre = f'{cliente_id}-{uuid.uuid4().hex[:8]}.pdf'
    (CARPETA_CONTRATOS / nombre).write_bytes(contenido)
    return nombre


def ruta_contrato(cliente):
    if not cliente or not cliente.get('contrato_archivo'):
        return None
    ruta = (CARPETA_CONTRATOS / cliente['contrato_archivo']).resolve()
    # Nunca se sirve algo fuera de la carpeta de contratos
    if ruta.parent != CARPETA_CONTRATOS.resolve() or not ruta.exists():
        return None
    return ruta


def guardar_cliente(datos, contrato=None, cliente_id=None, usuario=''):
    """Crea (cliente_id=None) o actualiza un cliente. Devuelve el cliente."""
    juridica = datos['tipo_persona'] == 'juridica'
    relacion = datos['relacion']
    campos = {
        'tipo_persona': datos['tipo_persona'],
        'nombre': datos['nombre'].strip(),
        'tipo_documento': 'NIT' if juridica else datos['tipo_documento'],
        'documento': normalizar_nit(datos['documento']),
        'representante_legal': datos['representante_legal'].strip() if juridica else '',
        'contacto': datos['contacto'].strip(),
        'correo': datos['correo'].strip().lower(),
        'telefono': datos['telefono'].strip(),
        'relacion': relacion,
        # Solo se guardan los datos de la relación elegida
        'contrato_numero': datos['contrato_numero'].strip() if relacion == 'contrato' else '',
        'contrato_inicio': datos['contrato_inicio'].strip() if relacion == 'contrato' else '',
        'contrato_fin': datos['contrato_fin'].strip() if relacion == 'contrato' else '',
        'compra_referencia': datos['compra_referencia'].strip() if relacion != 'contrato' else '',
        'compra_fecha': datos['compra_fecha'].strip() if relacion != 'contrato' else '',
    }
    anterior = None
    with almacen.bloqueo():
        lista = almacen.leer(TABLA)
        if cliente_id:
            cliente = next((c for c in lista if c['id'] == cliente_id), None)
            if cliente is None:
                return None
            cliente.update(campos, actualizado=_ahora(), actualizado_por=usuario)
        else:
            cliente = {'id': uuid.uuid4().hex[:12], **campos, 'contrato_archivo': '', 'contrato_nombre': '',
                       'creado': _ahora(), 'creado_por': usuario}
            lista.append(cliente)
        if contrato is not None:
            anterior = ruta_contrato(cliente)
            cliente['contrato_archivo'] = _guardar_contrato(cliente['id'], contrato['contenido'])
            cliente['contrato_nombre'] = contrato['nombre'][:120]
        almacen.escribir(TABLA, lista)
    if anterior:
        anterior.unlink(missing_ok=True)
    return cliente


def eliminar_cliente(cliente_id):
    """Devuelve (cliente, error). Las cotizaciones y facturas conservan su nombre."""
    with almacen.bloqueo():
        lista = almacen.leer(TABLA)
        cliente = next((c for c in lista if c['id'] == cliente_id), None)
        if cliente is None:
            return None, 'Ese cliente ya no existe.'
        archivo = ruta_contrato(cliente)
        almacen.escribir(TABLA, [c for c in lista if c['id'] != cliente_id])
    if archivo:
        archivo.unlink(missing_ok=True)
    return cliente, None

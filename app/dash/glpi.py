"""Consulta de tickets en GLPI por medio de su API REST.

Configuración en .env:
    GLPI_URL         dirección de GLPI, por ejemplo https://glpi.miempresa.com
    GLPI_APP_TOKEN   Configuración > General > API > cliente de la API
    GLPI_USER_TOKEN  Preferencias del usuario > Token de la API remota

Si GLPI no está configurado, la lista sale vacía y la página explica cómo conectarlo.
"""
import html
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager

# Estados de ticket en GLPI
NUEVO, ASIGNADO, PLANIFICADO, PENDIENTE, RESUELTO, CERRADO = 1, 2, 3, 4, 5, 6
ESTADOS = {
    NUEVO: 'Nuevo', ASIGNADO: 'En curso (asignado)', PLANIFICADO: 'En curso (planificado)',
    PENDIENTE: 'Pendiente', RESUELTO: 'Resuelto', CERRADO: 'Cerrado',
}
PRIORIDADES = {1: 'Muy baja', 2: 'Baja', 3: 'Media', 4: 'Alta', 5: 'Muy alta', 6: 'Mayor'}
URGENCIAS = {1: 'Muy baja', 2: 'Baja', 3: 'Media', 4: 'Alta', 5: 'Muy alta'}
TIPOS = {1: 'Incidencia', 2: 'Solicitud'}

# Campos de la búsqueda de tickets en GLPI
CAMPOS = {'id': 2, 'titulo': 1, 'prioridad': 3, 'solicitante': 4, 'tecnico': 5, 'estado': 12, 'fecha': 15}

CACHE_SEGUNDOS = 60
TIEMPO_ESPERA = 6

_cache = {'momento': 0, 'tickets': None}


def configurado():
    return all(os.environ.get(k) for k in ('GLPI_URL', 'GLPI_APP_TOKEN', 'GLPI_USER_TOKEN'))


def url_ticket(ticket_id):
    if not configurado():
        return None
    return f"{os.environ['GLPI_URL'].rstrip('/')}/front/ticket.form.php?id={ticket_id}"


def _pedir(ruta, encabezados, parametros=None, datos=None):
    url = f"{os.environ['GLPI_URL'].rstrip('/')}/apirest.php/{ruta}"
    if parametros:
        url += '?' + urllib.parse.urlencode(parametros)
    cuerpo_envio = json.dumps(datos).encode('utf-8') if datos is not None else None
    peticion = urllib.request.Request(url, data=cuerpo_envio, headers=encabezados,
                                      method='POST' if datos is not None else 'GET')
    with urllib.request.urlopen(peticion, timeout=TIEMPO_ESPERA) as respuesta:
        cuerpo = respuesta.read().decode('utf-8')
    return json.loads(cuerpo) if cuerpo else None


@contextmanager
def _sesion():
    # Abre una sesión en la API de GLPI y la cierra al terminar
    base = {'App-Token': os.environ['GLPI_APP_TOKEN'], 'Content-Type': 'application/json'}
    sesion = _pedir('initSession', {**base, 'Authorization': f"user_token {os.environ['GLPI_USER_TOKEN']}"})
    encabezados = {**base, 'Session-Token': sesion['session_token']}
    try:
        yield encabezados
    finally:
        try:
            _pedir('killSession', encabezados)
        except Exception:
            pass


def _texto(valor):
    # GLPI separa varios valores con "$#$" (por ejemplo, varios técnicos)
    if valor is None:
        return ''
    if isinstance(valor, list):
        return ', '.join(str(v) for v in valor if v)
    return str(valor).replace('$#$', ', ')


def _consultar():
    parametros = {
        # 'notold' = todos los tickets que no están resueltos ni cerrados
        'criteria[0][field]': CAMPOS['estado'],
        'criteria[0][searchtype]': 'equals',
        'criteria[0][value]': 'notold',
        'sort': CAMPOS['id'],
        'order': 'DESC',
        'range': '0-199',
    }
    for i, campo in enumerate(CAMPOS.values()):
        parametros[f'forcedisplay[{i}]'] = campo
    with _sesion() as encabezados:
        resultado = _pedir('search/Ticket', encabezados, parametros) or {}

    tickets = []
    for fila in resultado.get('data', []):
        tickets.append({
            'id': int(fila.get(str(CAMPOS['id']), 0)),
            'titulo': _texto(fila.get(str(CAMPOS['titulo']))),
            'estado': int(fila.get(str(CAMPOS['estado'])) or 0),
            'prioridad': int(fila.get(str(CAMPOS['prioridad'])) or 0),
            'solicitante': _texto(fila.get(str(CAMPOS['solicitante']))),
            'tecnico': _texto(fila.get(str(CAMPOS['tecnico']))),
            'fecha': _texto(fila.get(str(CAMPOS['fecha'])))[:16],
        })
    return tickets


def validar_ticket(titulo, descripcion, tipo, urgencia):
    errores = {}
    if len(titulo.strip()) < 5:
        errores['titulo'] = 'Escribe un título de al menos 5 caracteres.'
    if len(descripcion.strip()) < 10:
        errores['descripcion'] = 'Describe el problema (al menos 10 caracteres).'
    if tipo not in TIPOS:
        errores['tipo'] = 'Elige el tipo.'
    if urgencia not in URGENCIAS:
        errores['urgencia'] = 'Elige la urgencia.'
    return errores


def crear_ticket(titulo, descripcion, tipo, urgencia, cliente, autor):
    """Crea el ticket en GLPI y devuelve su número.

    El ticket queda a nombre del usuario dueño del token de la API; por eso
    la descripción indica quién lo creó desde el panel.
    """
    contenido = html.escape(descripcion.strip()).replace('\n', '<br>')
    detalles = [f'<b>Creado desde el panel por:</b> {html.escape(autor)}']
    if cliente.strip():
        detalles.insert(0, f'<b>Cliente:</b> {html.escape(cliente.strip())}')
    entrada = {
        'name': titulo.strip(),
        'content': f"<p>{contenido}</p><p>{'<br>'.join(detalles)}</p>",
        'type': tipo,
        'urgency': urgencia,
    }
    try:
        with _sesion() as encabezados:
            respuesta = _pedir('Ticket', encabezados, datos={'input': entrada})
    except urllib.error.HTTPError as error:
        # GLPI responde ["CÓDIGO", "mensaje"] cuando rechaza la petición
        detalle = error.read().decode('utf-8', 'replace')[:200]
        raise RuntimeError(f'GLPI rechazó el ticket ({error.code}): {detalle}') from error
    except OSError as error:
        raise RuntimeError(f'No se pudo conectar con GLPI ({error}).') from error

    # Se borra la caché para que el ticket nuevo aparezca de inmediato
    _cache.update(momento=0, tickets=None)
    return (respuesta or {}).get('id')


def obtener():
    """Devuelve (tickets, origen, error). origen es 'glpi' o 'sin_configurar'."""
    if not configurado():
        return [], 'sin_configurar', None

    if _cache['tickets'] is not None and time.time() - _cache['momento'] < CACHE_SEGUNDOS:
        return _cache['tickets'], 'glpi', None

    try:
        tickets = _consultar()
    except Exception as error:
        # Si GLPI no responde, se muestran los últimos datos conocidos
        if _cache['tickets'] is not None:
            return _cache['tickets'], 'glpi', f'No se pudo actualizar desde GLPI ({error}).'
        return [], 'glpi', f'No se pudo conectar con GLPI ({error}).'

    _cache.update(momento=time.time(), tickets=tickets)
    return tickets, 'glpi', None


# Tickets resueltos o cerrados en los últimos 30 días
_cache_cerrados = {'momento': 0, 'total': None}


def cerrados_recientes(dias=30):
    """Cuántos tickets se resolvieron o cerraron en los últimos `dias`. None si GLPI no responde."""
    if not configurado():
        return None
    if _cache_cerrados['total'] is not None and time.time() - _cache_cerrados['momento'] < CACHE_SEGUNDOS:
        return _cache_cerrados['total']
    desde = time.strftime('%Y-%m-%d 00:00:00', time.localtime(time.time() - dias * 86400))
    parametros = {
        # 'old' = resueltos y cerrados; 17 = fecha de solución
        'criteria[0][field]': CAMPOS['estado'], 'criteria[0][searchtype]': 'equals', 'criteria[0][value]': 'old',
        'criteria[1][link]': 'AND', 'criteria[1][field]': 17, 'criteria[1][searchtype]': 'morethan',
        'criteria[1][value]': desde, 'range': '0-0',
    }
    try:
        with _sesion() as encabezados:
            total = int((_pedir('search/Ticket', encabezados, parametros) or {}).get('totalcount', 0))
    except Exception:
        return _cache_cerrados['total']
    _cache_cerrados.update(momento=time.time(), total=total)
    return total


def resumen(tickets):
    nuevos = [t for t in tickets if t['estado'] == NUEVO]
    pendientes = [t for t in tickets if t['estado'] == PENDIENTE]
    en_curso = [t for t in tickets if t['estado'] in (ASIGNADO, PLANIFICADO)]
    return {
        'nuevos': len(nuevos),
        'pendientes': len(pendientes),
        'en_curso': len(en_curso),
        'alertas': len(nuevos) + len(pendientes),
        'ultimos_nuevos': [{'id': t['id'], 'titulo': t['titulo']}
                           for t in sorted(nuevos, key=lambda t: t['id'], reverse=True)[:5]],
    }

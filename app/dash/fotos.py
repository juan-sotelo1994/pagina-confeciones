"""Fotos de los productos: se guardan en app/data/fotos/ y se muestran en el sitio público.

El nombre del archivo es aleatorio (nunca el que trae el navegador) y el tipo se
decide por el contenido, no por la extensión.
"""
import re
import uuid

from nucleo import almacen

CARPETA = almacen.CARPETA / 'fotos'
TAMANO = 5 * 1024 * 1024  # 5 MB por foto
MAXIMO = 4                # fotos por producto


def _extension(contenido):
    if contenido.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if contenido.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if contenido[:4] == b'RIFF' and contenido[8:12] == b'WEBP':
        return 'webp'
    return None


def validar(archivos, conservadas=0):
    """Revisa las fotos subidas. Devuelve ([(contenido, extensión)], error)."""
    nuevas = []
    for archivo in archivos:
        if not archivo or not archivo.filename:
            continue
        contenido = archivo.read(TAMANO + 1)
        if len(contenido) > TAMANO:
            return [], f'{archivo.filename}: supera los 5 MB.'
        extension = _extension(contenido)
        if extension is None:
            return [], f'{archivo.filename}: usa una foto JPG, PNG o WebP.'
        nuevas.append((contenido, extension))
    if conservadas + len(nuevas) > MAXIMO:
        return [], f'Máximo {MAXIMO} fotos por producto.'
    return nuevas, None


def guardar(nuevas):
    CARPETA.mkdir(parents=True, exist_ok=True)
    nombres = []
    for contenido, extension in nuevas:
        nombre = f'{uuid.uuid4().hex}.{extension}'
        (CARPETA / nombre).write_bytes(contenido)
        nombres.append(nombre)
    return nombres


def eliminar(nombres):
    for nombre in nombres:
        if re.fullmatch(r'[0-9a-f]{32}\.(jpg|png|webp)', nombre):
            (CARPETA / nombre).unlink(missing_ok=True)

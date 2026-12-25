"""Conexión a PostgreSQL (DATABASE_URL en el archivo .env).

    with db.conectar() as cx:     # conexión propia: se confirma al salir, o se deshace si hubo un error
        fila = cx.execute('SELECT ... WHERE id = %s', (id,)).fetchone()   # dict

    with db.sesion() as cx:       # la conexión de la petición: se comparte y se cierra al terminar la página
        ...
"""
import os
from contextlib import contextmanager
from contextvars import ContextVar

import psycopg
from flask import has_app_context
from psycopg.rows import dict_row

Error = psycopg.Error
_actual = ContextVar('conexion', default=None)


def conectar(**opciones):
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('Falta DATABASE_URL en el archivo .env.')
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=5, **opciones)


@contextmanager
def sesion():
    cx = _actual.get()
    if cx is not None and not cx.closed:
        yield cx
        return
    cx = conectar(autocommit=True)
    _actual.set(cx)
    try:
        yield cx
    finally:
        # Dentro de una página se deja abierta para las demás consultas; la cierra cerrar()
        if not has_app_context():
            cerrar()


def cerrar(_error=None):
    cx = _actual.get()
    if cx is not None:
        _actual.set(None)
        cx.close()

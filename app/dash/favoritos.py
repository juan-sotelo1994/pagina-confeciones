"""Favoritos del menú lateral, guardados por usuario en la tabla favoritos (en el orden en que se agregaron).

Quien todavía no ha elegido los suyos ve los favoritos iniciales.
"""
from nucleo import almacen, db

INICIALES = ['inicio', 'cotizaciones']
MAXIMO = 15


def de_usuario(usuario):
    with db.sesion() as cx:
        fila = cx.execute('SELECT opciones FROM favoritos WHERE usuario = %s', (usuario,)).fetchone()
    return fila['opciones'] if fila else list(INICIALES)


def alternar(usuario, clave):
    """Agrega la opción si no estaba o la quita si ya estaba. Devuelve (lista, error)."""
    with almacen.bloqueo() as cx:
        lista = de_usuario(usuario)
        if clave in lista:
            lista.remove(clave)
        elif len(lista) >= MAXIMO:
            return lista, f'Puedes tener hasta {MAXIMO} favoritos.'
        else:
            lista.append(clave)
        cx.execute('INSERT INTO favoritos (usuario, opciones) VALUES (%s, %s) '
                   'ON CONFLICT (usuario) DO UPDATE SET opciones = EXCLUDED.opciones', (usuario, lista))
    return lista, None

"""Crea las tablas en PostgreSQL a partir de db/esquema.sql.

Uso (desde la carpeta del proyecto):
    .venv\\Scripts\\python.exe db\\crear_tablas.py

Se puede ejecutar varias veces: las tablas que existen no se tocan.
"""
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent


def main():
    load_dotenv(RAIZ / '.env')
    url = os.environ.get('DATABASE_URL')
    if not url:
        sys.exit('Falta DATABASE_URL en el archivo .env.')
    with psycopg.connect(url) as conexion:
        conexion.execute((Path(__file__).parent / 'esquema.sql').read_text(encoding='utf-8'))
        tablas = conexion.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
                                  "AND table_type = 'BASE TABLE' ORDER BY table_name").fetchall()
    print('Tablas:', ', '.join(t for (t,) in tablas))


if __name__ == '__main__':
    main()

from flask import Flask, render_template
from dotenv import load_dotenv
import os

import psycopg


# Variables secretas desde el archivo .env (no se sube a GitHub)
load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY')
if not app.secret_key:
    raise SystemExit('Falta SECRET_KEY. Copia .env.example como .env y llena los valores (ver README.md).')
app.config['MAX_CONTENT_LENGTH'] = 24 * 1024 * 1024  # subidas de archivos (fotos y contratos en PDF)
# Otros sitios no pueden enviar formularios al panel usando la sesión abierta
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'


# registro de las importaciones y configuraciones
from auth import autenticar
from dash import dashboard_bp
from web import web_bp
from nucleo import db


# Registro de blueprints
app.register_blueprint(web_bp)
app.register_blueprint(autenticar)
app.register_blueprint(dashboard_bp)


# La conexión a PostgreSQL se abre al necesitarla y se cierra al terminar cada página
app.teardown_appcontext(db.cerrar)


@app.errorhandler(psycopg.OperationalError)
def sin_base(error):
    app.logger.error('Sin conexión a PostgreSQL: %s', error)
    return render_template('error_base.html', mensaje='No hay conexión con la base de datos. Intenta de nuevo en un momento.'), 503


@app.errorhandler(psycopg.errors.UndefinedTable)
@app.errorhandler(psycopg.errors.UndefinedColumn)
def sin_tablas(error):
    app.logger.error('Faltan tablas. Ejecuta: .venv\\Scripts\\python.exe db\\crear_tablas.py (%s)', error)
    return render_template('error_base.html', mensaje='La página está en mantenimiento. Intenta de nuevo en un momento.'), 503


if __name__ == '__main__':
    app.run(debug=os.environ.get('FLASK_DEBUG', '1') == '1',
            host=os.environ.get('HOST', '127.0.0.1'), port=int(os.environ.get('PORT') or 5712))

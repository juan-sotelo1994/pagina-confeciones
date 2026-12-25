import os
import re
from urllib.parse import quote

from dotenv import load_dotenv
from flask import Blueprint, abort, render_template, request, send_from_directory

load_dotenv()

# Blueprint del sitio público (la página que ven los clientes)
web_bp = Blueprint('web', __name__)


def _digitos(texto):
    return re.sub(r'\D', '', texto or '')


# Datos de la empresa: se escriben en .env y se usan en todas las plantillas y en los PDF.
# Lo que esté vacío no se muestra
EMPRESA = {
    'nombre': 'Confecciones Yomis',
    'lema': 'Prendas listas y por encargo',
    'telefono': os.environ.get('EMPRESA_TELEFONO', '').strip(),
    'correo': os.environ.get('EMPRESA_CORREO', '').strip(),
    'direccion': os.environ.get('EMPRESA_DIRECCION', '').strip(),
    'nit': os.environ.get('EMPRESA_NIT', '').strip(),
    'whatsapp': _digitos(os.environ.get('EMPRESA_WHATSAPP')),  # con indicativo: 573001234567
}


def enlace_whatsapp(mensaje=''):
    """Abre un chat con el taller y el mensaje ya escrito. Vacío si falta EMPRESA_WHATSAPP."""
    if not EMPRESA['whatsapp']:
        return ''
    return f"https://wa.me/{EMPRESA['whatsapp']}" + (f'?text={quote(mensaje)}' if mensaje else '')


@web_bp.app_context_processor
def datos_empresa():
    return {'empresa': EMPRESA, 'whatsapp': enlace_whatsapp}


def _para_mostrar(producto):
    """Solo lo que puede ver el público: sin costos, precios de negociación ni cantidades en existencia."""
    from dash import catalogo  # aquí para evitar importaciones circulares
    por_encargo = producto.get('modo') == catalogo.POR_ENCARGO
    precio = None
    if producto.get('web') == catalogo.CON_PRECIO:
        precio = round((producto.get('precio') or 0) * (1 + int(producto.get('iva') or 0) / 100))
    variantes = [{'talla': v['talla'], 'color': v['color'], 'disponible': por_encargo or v['stock'] > 0}
                 for v in producto.get('variantes') or []]
    unicos = lambda campo: list(dict.fromkeys(v[campo] for v in variantes if v[campo]))
    return {**{k: producto.get(k, '') for k in ('id', 'codigo', 'nombre', 'categoria', 'marca', 'tela', 'descripcion')},
            'fotos': producto.get('fotos') or [], 'precio': precio, 'por_encargo': por_encargo, 'variantes': variantes,
            'tallas': unicos('talla'), 'colores': unicos('color'),
            'disponible': por_encargo or (producto.get('stock') or 0) > 0}


def _publicados():
    from dash import catalogo
    return [_para_mostrar(p) for p in catalogo.publicados()]


@web_bp.route('/')
def inicio():
    productos = _publicados()
    return render_template('web/index.html', destacados=productos[:4], total=len(productos))


@web_bp.route('/catalogo')
def catalogo():
    productos = _publicados()
    categorias = sorted({p['categoria'] for p in productos})
    filtro = request.args.get('categoria', '')
    return render_template('web/catalogo.html', categorias=categorias, filtro=filtro if filtro in categorias else '',
                           productos=[p for p in productos if filtro not in categorias or p['categoria'] == filtro])


@web_bp.route('/catalogo/<producto_id>')
def producto(producto_id):
    p = next((p for p in _publicados() if p['id'] == producto_id), None)
    if p is None:
        abort(404)
    return render_template('web/producto.html', p=p)


@web_bp.route('/fotos/<nombre>')
def foto(nombre):
    from dash import fotos
    respuesta = send_from_directory(fotos.CARPETA, nombre, max_age=86400)
    respuesta.headers['X-Content-Type-Options'] = 'nosniff'
    return respuesta

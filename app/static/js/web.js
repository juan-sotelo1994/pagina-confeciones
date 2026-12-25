// =========================================================
// Sitio público — interacciones
// =========================================================

document.getElementById('year').textContent = new Date().getFullYear();

// Encabezado con borde al bajar
const header = document.getElementById('site-header');
const alBajar = () => header.classList.toggle('scrolled', window.scrollY > 20);
window.addEventListener('scroll', alBajar, { passive: true });
alBajar();

// Menú móvil
const toggle = document.getElementById('nav-toggle');
const nav = document.getElementById('main-nav');
toggle.addEventListener('click', () => {
    toggle.setAttribute('aria-expanded', nav.classList.toggle('open'));
});
nav.addEventListener('click', (e) => {
    if (!e.target.closest('a')) return;
    nav.classList.remove('open');
    toggle.setAttribute('aria-expanded', 'false');
});

// Ficha de una prenda: talla, color y mensaje de WhatsApp
const pedido = document.getElementById('pedido');
if (pedido) {
    const variantes = JSON.parse(pedido.dataset.variantes);
    const porEncargo = pedido.dataset.porEncargo === '1';
    const estado = document.getElementById('estado');
    const pedir = document.getElementById('pedir');

    pedido.addEventListener('change', () => {
        const elegido = (n) => (pedido.querySelector(`[name="${n}"]:checked`) || {}).value;
        const talla = elegido('talla');
        const color = elegido('color');
        const coinciden = variantes.filter((v) => (!talla || v.talla === talla) && (!color || v.color === color));
        if (!coinciden.length) estado.textContent = 'No tenemos esa combinación. Escríbenos y vemos si la podemos hacer.';
        else if (porEncargo) estado.textContent = 'La hacemos por encargo.';
        else estado.textContent = coinciden.some((v) => v.disponible) ? 'Disponible.' : 'Agotada por ahora. Escríbenos y te decimos cuándo vuelve.';
        if (pedir) {
            const lineas = [`Hola, me interesa: ${pedido.dataset.prenda}`];
            if (talla) lineas.push(`Talla: ${talla}`);
            if (color) lineas.push(`Color: ${color}`);
            pedir.href = `${pedido.dataset.whatsapp}?text=${encodeURIComponent(lineas.join('\n'))}`;
        }
    });
    pedido.addEventListener('submit', (e) => e.preventDefault());

    document.querySelectorAll('[data-foto]').forEach((b) => b.addEventListener('click', () => {
        document.querySelector('.detalle-fotos .principal').src = b.dataset.foto;
    }));
}

// Formulario de productos: tallas, colores y fotos.
// Se carga después de dash.js, que llena el resto de los campos al abrir «Nuevo» o «Editar».
(() => {
    const form = document.getElementById('form-item');
    const filas = document.getElementById('var-filas');
    if (!form || !filas) return;

    const oculto = document.getElementById('variantes-json');
    const tallas = document.getElementById('var-tallas');
    const colores = document.getElementById('var-colores');
    const cajaFotos = document.getElementById('fotos-actuales');
    let variantes = [];

    // Con tallas o colores, las existencias generales se calculan solas
    const alternarStock = () => {
        form.querySelectorAll('[data-solo-sin-variantes]').forEach((n) => { n.hidden = variantes.length > 0; });
    };

    const campo = (v, clave, etiqueta, extra = {}) => {
        const input = Object.assign(document.createElement('input'),
            { type: 'text', value: v[clave] ?? '', placeholder: etiqueta, maxLength: 30, ...extra });
        input.setAttribute('aria-label', etiqueta);
        input.addEventListener('input', () => { v[clave] = input.value; });
        return input;
    };

    const pintar = () => {
        filas.replaceChildren(...variantes.map((v, i) => {
            const fila = document.createElement('div');
            fila.className = 'variante-fila';
            const quitar = Object.assign(document.createElement('button'),
                { type: 'button', className: 'icon-btn', innerHTML: '<i class="fa-solid fa-xmark"></i>' });
            quitar.setAttribute('aria-label', `Quitar ${v.talla || ''} ${v.color || ''}`.trim());
            quitar.addEventListener('click', () => { variantes.splice(i, 1); pintar(); });
            fila.append(campo(v, 'talla', 'Talla'), campo(v, 'color', 'Color'),
                campo(v, 'stock', 'Existencias', { inputMode: 'numeric', maxLength: 6, className: 'num' }), quitar);
            return fila;
        }));
        alternarStock();
    };

    const pintarFotos = (fotos) => {
        cajaFotos.replaceChildren(...fotos.map((nombre) => {
            const etiqueta = document.createElement('label');
            const img = Object.assign(document.createElement('img'), { src: cajaFotos.dataset.ruta.replace('NOMBRE', nombre), alt: 'Foto del producto' });
            const casilla = Object.assign(document.createElement('input'), { type: 'checkbox', name: 'quitar_foto', value: nombre });
            const texto = document.createElement('span');
            texto.append(casilla, ' Quitar');
            etiqueta.append(img, texto);
            return etiqueta;
        }));
    };

    const separar = (input) => input.value.split(',').map((x) => x.trim()).filter(Boolean);

    // Todas las combinaciones de tallas y colores que todavía no están
    document.getElementById('var-combinar').addEventListener('click', () => {
        const t = separar(tallas);
        const c = separar(colores);
        if (!t.length && !c.length) { tallas.focus(); return; }
        const clave = (v) => `${v.talla}|${v.color}`.toLowerCase();
        const existentes = new Set(variantes.map(clave));
        (t.length ? t : ['']).forEach((talla) => (c.length ? c : ['']).forEach((color) => {
            const v = { talla, color, stock: 0 };
            if (!existentes.has(clave(v))) { existentes.add(clave(v)); variantes.push(v); }
        }));
        tallas.value = '';
        colores.value = '';
        pintar();
    });

    document.getElementById('var-agregar').addEventListener('click', () => {
        variantes.push({ talla: '', color: '', stock: 0 });
        pintar();
        filas.lastElementChild.querySelector('input').focus();
    });

    document.querySelectorAll('[data-item], [data-item-nuevo]').forEach((boton) => {
        boton.addEventListener('click', () => {
            const datos = 'itemNuevo' in boton.dataset ? {} : JSON.parse(boton.dataset.item);
            variantes = structuredClone(datos.variantes || []);
            form.elements.fotos_nuevas.value = '';
            tallas.value = '';
            colores.value = '';
            form.querySelectorAll('.error-campo').forEach((n) => n.remove());
            pintar();
            pintarFotos(datos.fotos || []);
        });
    });

    form.addEventListener('submit', () => { oculto.value = JSON.stringify(variantes); });

    // Si el formulario volvió con errores, se recupera lo que ya se había escrito
    try { variantes = JSON.parse(oculto.value || '[]'); } catch (e) { variantes = []; }
    pintar();
    pintarFotos(JSON.parse(cajaFotos.dataset.fotos));
})();

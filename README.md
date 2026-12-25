# Confecciones Yomis

Sitio público con catálogo y panel administrativo del taller. Hecho con Flask.

- **Sitio público** (`/`): prendas publicadas, con fotos, tallas y colores, y pedido por WhatsApp.
- **Panel** (`/dashboard`): clientes, cotizaciones con PDF, órdenes de compra, producción por etapas,
  facturas, productos, servicios, proveedores, tickets (GLPI), usuarios y permisos.

## Instalar (Windows)

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

Llena `SECRET_KEY`, `DATABASE_URL` y los datos de la empresa en `.env`. Luego:

```powershell
powershell -ExecutionPolicy Bypass -File db\crear_base.ps1
.venv\Scripts\python.exe db\crear_tablas.py
.venv\Scripts\python.exe db\crear_superadmin.py
.venv\Scripts\python.exe app\app.py
```

La página queda en http://127.0.0.1:5712

## Cómo se conecta todo

1. Cada producto se vende **con existencias** (por talla y color) o **por encargo**.
2. Al aprobar una cotización se crea la orden de compra y la factura, se descuentan las existencias
   y lo que es por encargo pasa a **Producción**.
3. Producción avanza por etapas: por iniciar, corte, confección, acabados, lista y entregada.
   Lo que se fabrica para tener en existencia entra solo al inventario al terminar.

## Dónde se guardan los datos

Todo está en PostgreSQL (tablas en `db/esquema.sql`), menos las fotos y los contratos en PDF, que son
archivos en `app/data/` y no se suben a GitHub. La copia de seguridad necesita las dos cosas:

```powershell
& "C:\Program Files\PostgreSQL\18\bin\pg_dump.exe" -U postgres -h 127.0.0.1 -Fc -f copia.dump confecciones_yomis
```

y una copia de la carpeta `app/data/`. Si el esquema cambia, vuelve a ejecutar `db\crear_tablas.py`: crea
las tablas que falten y no toca las que ya existen.

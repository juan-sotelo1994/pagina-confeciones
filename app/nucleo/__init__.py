"""Servicios de apoyo que usan todos los módulos del panel.

- almacen:  lectura y escritura de los datos del panel en PostgreSQL
- db:       conexión a PostgreSQL (DATABASE_URL del .env)
- correo:   envío de correos por SMTP
- mensajes: SMS o WhatsApp (Twilio o WhatsApp Cloud API)
"""

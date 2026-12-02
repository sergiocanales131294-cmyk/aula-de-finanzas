# Aula de Finanzas

Plataforma educativa de curso de finanzas online con suscripcion mensual ($29),
pagos via PayPal y Binance USDT, panel de admin independiente, editor visual,
programa de referidos con retiros, certificados verificables y herramientas de
marketing con imagenes publicitarias.

## Despliegue en Render

1. Sube este repo a GitHub.
2. En Render: New -> Web Service -> conecta el repo.
3. Configura variables de entorno (ver `.env.example`):
   - `SECRET_KEY` (>= 32 chars aleatorio)
   - `ADMIN_EMAILS` = tu correo (te da acceso al panel admin)
   - `PAYPAL_CLIENT_ID` + `PAYPAL_APP_SECRET` (PayPal) o
   - `USDT_TRC20_ADDRESS` (Binance USDT TRC20)
4. Render despliega automaticamente. URL: https://aula-de-finanzas.onrender.com

## Estructura

- `app/main.py` - aplicacion FastAPI (rutas, pagos, admin, referidos)
- `app/templates/` - plantillas HTML (Jinja2)
- `app/static/` - CSS, JS, fuentes, anuncios
- `app/content/` - contenido del curso (modulos y lecciones en JSON)
- `app/schema.sql` - esquema SQLite
- `tests/` - pruebas
- `tools/` - utilidades de contenido

## Pagos

- **PayPal**: automatico. El alumno paga con tarjeta o saldo PayPal y el
  acceso se activa al instante. Requiere `PAYPAL_CLIENT_ID` + `PAYPAL_APP_SECRET`.
- **Binance USDT**: manual. El alumno paga 29 USDT a tu billetera TRC20 y
  envia el TXID. Tu verificas en el panel admin. Requiere `USDT_TRC20_ADDRESS`.

Los datos legales (`BUSINESS_NAME`, etc.) tienen defaults y **no bloquean**
los pagos; puedes empezar a vender con solo PayPal o USDT.

## Admin

- Panel admin: `/admin/panel` (solo correos en `ADMIN_EMAILS`).
- Editor visual de la landing: `/admin/editor`.
- Anuncios publicitarios: `/admin/anuncios` (subir, reemplazar).
- Verificacion de pagos USDT y retiros de referidos: en el panel.

## Referidos

- El alumno que completa el curso obtiene un codigo y enlace personal.
- Sus referidos generan comisiones ($20 o segun config).
- Retiros: desde `/referidos` cuando el saldo supera `$60`.
- Herramientas en `/referidos/herramientas`: imagenes listas para redes
  sociales con tu codigo y enlace incrustados.

## Licencia

Propietario. Todos los derechos reservados.

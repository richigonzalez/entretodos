# EntreTodos

El gasto funerario dividido entre la familia y cobrado a cada quien con **CoDi**, directo a la cuenta de la funeraria, usando la API de [pey](https://docs.pey.mx).

Proyecto para Hackatón México 2026. La especificación completa está en [`SPEC.md`](SPEC.md).

## Qué hace

- La funeraria crea el servicio (paquete y conceptos, anticipo, familiares).
- EntreTodos calcula la parte de cada familiar y genera un enlace personal para cada quien.
- Cada familiar paga desde su banco: **solicitud CoDi al celular** (`POST /codi/pn`), **QR CoDi** (`POST /codi/qr`) o **tarjeta** (`POST /payment-link/create`).
- Los webhooks firmados de pey (`codi.qr.payment_received`, `codi.pn.payment_received`, `payment_link.status_updated`) registran cada pago; al cubrirse el anticipo el servicio pasa a **confirmado** y al cubrirse el total a **liquidado**.
- Si un webhook no llega, la app consulta pey (`GET /transaction/{id}`, `GET /transaction/codi/qr/{id}`, `GET /payment-link/{id}`) al abrir la página y un cron diario concilia con `GET /transaction/api-key`.
- EntreTodos nunca toca el dinero: cada funeraria conecta su propia API key de pey y los pagos se depositan en su CLABE.

## Diseño

Sistema visual "Veladoras" ([`docs/DESIGN.md`](docs/DESIGN.md)): cada familiar es una veladora que se enciende cuando paga. Páginas de la familia en "noche" (morado luto), panel de la funeraria en claro, Funnel Display + Atkinson Hyperlegible Next, animaciones solo en CSS/JS propio (respetan `prefers-reduced-motion`) y CSP estricta sin estilos en línea.

## Stack

Django 5.2 + HTMX, Postgres, httpx, Standard Webhooks. Desplegado en Vercel (función Python + Neon Postgres + Vercel Cron).

| Ruta | Para quién |
| --- | --- |
| `/` | Página pública |
| `/registro/`, `/entrar/` | Funerarias |
| `/panel/` | Panel de la funeraria (servicios, cobros, conexión con pey, ajustes) |
| `/f/<token>/` | Quien coordina en la familia (verifica los últimos 4 dígitos de su celular) |
| `/a/<token>/` | Cada familiar: su parte y cómo pagar |
| `/webhooks/pey/<token>/` | Webhook de pey (uno por funeraria, firma verificada) |
| `/cron/conciliar/` | Conciliación diaria (requiere `Authorization: Bearer $CRON_SECRET`) |

## Desarrollo local

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
createdb entretodos   # o define DATABASE_URL
python manage.py migrate && python manage.py createcachetable
DEMO_PASSWORD=una-clave-local python manage.py seed_demo
python manage.py runserver
```

Demo local: `http://127.0.0.1:8000/a/demo-aportacion/` (familiar), `/f/demo-familia/` (coordinadora, últimos dígitos `0001`), panel con `demo@entretodos.mx`.

La demo trae siete servicios ficticios: uno a la mitad con pagos por CoDi, QR, tarjeta y en mostrador, un familiar autorizando en su banco y otra excluida; uno recién abierto, un borrador, uno confirmado con montos personalizados y un pago de más, dos liquidados y uno cancelado con saldo a devolver. Se recarga sola en cada deploy cuando cambia `DEMO_VERSION` y conserva la conexión con pey de la funeraria demo.

## Pruebas y calidad

```bash
ruff check . && ruff format --check .
python -m pytest --cov=funerals --cov=pey
```

La API de pey se simula con `httpx.MockTransport` (`conftest.py`); los webhooks de prueba se firman con la librería oficial de Standard Webhooks.

## Variables de entorno (Vercel)

| Variable | Uso |
| --- | --- |
| `DATABASE_URL` | La agrega la integración de Neon |
| `DJANGO_SECRET_KEY` | Obligatoria en producción; también deriva la llave que cifra API keys y teléfonos |
| `CRON_SECRET` | Vercel la manda en el cron; protege `/cron/conciliar/` |
| `SITE_URL` | URL pública (opcional; por defecto la de producción de Vercel) |
| `DEMO_PASSWORD` | Contraseña del usuario demo que crea el build |
| `SEED_DEMO` | `0` para no crear la demo en el build |

El build (`scripts/vercel_build.py`) corre `migrate`, `createcachetable` y `seed_demo`. Vercel corre `collectstatic` por su cuenta.

## Seguridad

- API keys, secretos de webhook y celulares cifrados en la base (Fernet).
- Webhooks: firma Standard Webhooks, idempotencia por `webhook-id` y por `transactionId`.
- Aislamiento por funeraria en cada consulta del panel; páginas por token con `noindex` y `no-store`.
- CSP estricta sin scripts ni estilos en línea.
- El concepto que ve el banco nunca incluye el nombre de la persona fallecida.
- Sin datos reales de terceros: la demo usa nombres y teléfonos ficticios (`55 0000 000x`).

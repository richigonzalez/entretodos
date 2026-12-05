# EntreTodos

El gasto funerario compartido entre la familia: cada quien coopera con **CoDi** desde la app de su banco, directo a la cuenta de la funeraria, usando la API de [pey](https://docs.pey.mx).

Proyecto para Hackatón México 2026. Para probarlo en producción, sigue [`docs/TESTING.md`](docs/TESTING.md); los componentes de terceros están en [`docs/THIRD_PARTY.md`](docs/THIRD_PARTY.md) y el documento de planeación original en [`SPEC.md`](SPEC.md).

## Qué hace

- La funeraria crea el servicio (paquete y conceptos, anticipo, familiares).
- EntreTodos le sugiere un monto a cada familiar y genera un enlace personal para cada quien. Cada quien puede poner más o menos; lo que alguien pone de más (o lo que llega de otras personas) baja lo sugerido a quienes no han cooperado, y un faltante nunca se le sube a nadie.
- Cada familiar coopera desde su banco: **solicitud CoDi al celular** (`POST /codi/pn`), **QR CoDi** (`POST /codi/qr`) o **tarjeta** (`POST /payment-link/create`).
- Quien no es de la familia también puede cooperar: con un enlace público por servicio, o con la **pantalla para la sala de velación**, un QR CoDi de monto abierto (`amount: 0`) donde cada quien escribe la cantidad en su banco. Vence a las pocas horas, nunca después de «Liquidar antes de», y desaparece cuando el servicio queda cubierto.
- Los webhooks firmados de pey (`codi.qr.payment_received`, `codi.pn.payment_received`, `payment_link.status_updated`) registran cada pago; al cubrirse el anticipo el servicio pasa a **confirmado** y al cubrirse el total a **liquidado**.
- Si un webhook no llega, la app consulta pey (`GET /transaction/{id}`, `GET /transaction/codi/qr/{id}`, `GET /payment-link/{id}`) al abrir la página y un cron diario concilia con `GET /transaction/api-key`.
- EntreTodos nunca toca el dinero: cada funeraria conecta su propia API key de pey y los pagos se depositan en su CLABE.

## Diseño

Sistema visual "Veladoras" ([`docs/DESIGN.md`](docs/DESIGN.md)): cada familiar es una veladora que se enciende cuando coopera. Páginas de la familia en "noche" (morado luto), panel de la funeraria en claro, Funnel Display + Atkinson Hyperlegible Next, animaciones solo en CSS/JS propio (respetan `prefers-reduced-motion`) y CSP estricta sin estilos en línea.

## Stack

Django 5.2 + HTMX, Postgres, httpx, Standard Webhooks. Desplegado en Vercel (función Python + Neon Postgres + Vercel Cron).

| Ruta | Para quién |
| --- | --- |
| `/` | Página pública |
| `/registro/`, `/entrar/` | Funerarias |
| `/panel/` | Panel de la funeraria (servicios, cobros, conexión con pey, ajustes) |
| `/f/<token>/` | Quien coordina en la familia (verifica los últimos 4 dígitos de su celular) |
| `/a/<token>/` | Cada familiar: lo sugerido y cómo cooperar |
| `/cooperar/<token>/` | Quien no es de la familia: coopera con lo que quiera |
| `/sala/<token>/` | Pantalla para la sala de velación: QR CoDi de monto abierto |
| `/webhooks/pey/<token>/` | Webhook de pey (uno por funeraria, firma verificada) |
| `/cron/conciliar/` | Conciliación diaria (requiere `Authorization: Bearer $CRON_SECRET`) |

## Ambientes

| | Producción | Staging | Local |
| --- | --- | --- | --- |
| Rama | `main` | `develop` | la tuya |
| URL | https://entretodos-psi.vercel.app | https://entretodos-staging.vercel.app (pide sesión de Vercel) | http://127.0.0.1:8000 |
| Base de datos | Neon `entretodos-db` | Neon `entretodos-staging-db` | Postgres local |
| Cobros | **Reales** con pey | Simulados | Simulados (`PEY_LIVE=1` para usar una llave real) |
| Datos demo | Nunca se tocan en un deploy (`SEED_DEMO=0`) | Se recrean en cada deploy (`SEED_DEMO=reset`) | `manage.py seed_demo` |
| Correos | A los destinatarios reales | Todos a `EMAIL_REDIRECT_TO`, con `[Staging]` en el asunto | En la consola |

Vercel solo despliega `main` y `develop` (`git.deploymentEnabled` en `vercel.json`); las demás ramas pasan por CI.

**Cobros simulados.** Fuera de producción, `funerals.services.client_for` regresa `pey.simulated.SimulatedPeyClient`
aunque la funeraria tenga una llave guardada, y la página de conexión no acepta llaves nuevas. Cada cobro
pendiente muestra un botón «Simular pago» (en la página del familiar, junto al QR, en el panel del servicio y
en la prueba de conexión) que registra el pago por el mismo camino que un webhook de pey. Una franja en todas
las páginas avisa que los cobros son simulados.

Para el flujo de ramas, PRs y releases ver [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Desarrollo local

```bash
uv sync                      # crea .venv con las versiones exactas de uv.lock
createdb entretodos          # o define DATABASE_URL
uv run python manage.py migrate && uv run python manage.py createcachetable
DEMO_PASSWORD=una-clave-local uv run python manage.py seed_demo
uv run python manage.py runserver
```

Demo local: `http://127.0.0.1:8000/a/demo-aportacion/` (familiar), `/f/demo-familia/` (coordinadora, últimos dígitos `0001`), `/cooperar/demo/` y `/sala/demo/` (otras personas), panel con `demo@entretodos.mx`.

La demo trae siete servicios ficticios: uno a la mitad con pagos por CoDi, QR, tarjeta y en mostrador, un familiar autorizando en su banco, otra sin monto sugerido y cooperaciones de personas que no son de la familia (por enlace y desde la sala); uno recién abierto, un borrador, uno confirmado con montos sugeridos a mano y alguien que puso más de lo sugerido, dos liquidados y uno cancelado con saldo a devolver. Además trae el servicio de prueba para el jurado (`/f/jurado/`): doce familiares sin celular registrado, a cada uno se le sugiere $1.00 que **sí se cobra con CoDi** (QR o solicitud a tu propio número); con $3.60 (el anticipo de 30 %) se confirma y con $12 se liquida. Su enlace para otras personas es `/cooperar/jurado/` y su pantalla de sala, `/sala/jurado/` (QR fijo de $1.00). Quince minutos después de liquidarse, sus enlaces abren una ronda nueva idéntica y la pagada conserva su historial. Las fechas de los servicios ficticios avanzan con el calendario (`advance_demo_clock`), así que la demo se ve igual de vigente días después de sembrarla; los pagos reales nunca se tocan. En staging se recrea en cada deploy; en producción solo si se pone `SEED_DEMO=1` para un deploy (y solo cuando cambia `DEMO_VERSION`). Al recrearse conserva la conexión con pey de la funeraria demo.

## Pruebas y calidad

```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest --cov=funerals --cov=pey
```

La API de pey se simula con `httpx.MockTransport` (`conftest.py`); los webhooks de prueba se firman con la librería oficial de Standard Webhooks. Las pruebas corren con el comportamiento de producción (`PEY_LIVE=True`); las de `test_environments.py` cubren staging. CI además revisa `uv lock --check`, `check --deploy` con la configuración de producción y de staging, y `pip-audit` sobre `uv.lock`.

## Variables de entorno (Vercel)

| Variable | Producción | Staging (Preview) | Uso |
| --- | --- | --- | --- |
| `DATABASE_URL` y demás `DATABASE_*` | `entretodos-db` | `entretodos-staging-db` | Las agrega la integración de Neon, una base por ambiente |
| `DJANGO_SECRET_KEY` | propia | propia | Firma sesiones. `DJANGO_SECRET_KEY_FALLBACKS` acepta las anteriores al rotarla |
| `FIELD_ENCRYPTION_KEY` | recomendada | propia | Llave Fernet que cifra llaves de pey y celulares. Sin ella se deriva de `DJANGO_SECRET_KEY` |
| `SITE_URL` | `https://entretodos-psi.vercel.app` | `https://entretodos-staging.vercel.app` (rama `develop`) | URL pública para enlaces y webhooks |
| `CRON_SECRET` | sí | no | Vercel la manda al cron (solo corre en producción) |
| `SEED_DEMO` | `0` | `reset` | `0` no toca la demo, `1` la crea si cambió `DEMO_VERSION`, `reset` la recrea |
| `DEMO_PASSWORD` | sí | sí | Contraseña del usuario demo. Sin ella la cuenta demo no puede entrar |
| `EMAIL_REDIRECT_TO` | no | tu correo | Staging manda ahí todos los correos. Sin ella staging no envía correos |
| `EMAIL_SUBJECT_PREFIX` | no | `[Staging] ` | Prefijo del asunto |
| `RESEND_API_KEY`, `DEFAULT_FROM_EMAIL`, `DEMO_INBOX` | sí | sí | Correo por Resend |

`VERCEL_ENV` decide el ambiente: solo `production` cobra con pey (`settings.PEY_LIVE`).

El build (`scripts/vercel_build.py`) corre `migrate`, `createcachetable` y, según `SEED_DEMO`, `seed_demo`. Vercel instala desde `uv.lock` y corre `collectstatic` por su cuenta.

### Rotar llaves

- **`FIELD_ENCRYPTION_KEY`**: genera una con `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`, ponla en Vercel, mueve la anterior (si había) a `FIELD_ENCRYPTION_KEY_FALLBACKS`, despliega y corre `manage.py rotate_field_encryption` contra esa base. Los valores cifrados antes siguen legibles mientras la llave anterior esté en la lista.
- **`DJANGO_SECRET_KEY`**: pon la nueva y la anterior en `DJANGO_SECRET_KEY_FALLBACKS`; las sesiones y los datos cifrados con la llave derivada siguen funcionando.

## Seguridad

Detalle en [`SECURITY.md`](SECURITY.md).

- Solo producción cobra de verdad; staging y local simulan pey.
- API keys, secretos de webhook y celulares cifrados en la base (Fernet, con rotación).
- Webhooks: firma Standard Webhooks, idempotencia por `webhook-id` y por `transactionId`.
- Aislamiento por funeraria en cada consulta del panel; páginas por token con `noindex` y `no-store`.
- CSP estricta sin scripts ni estilos en línea; hosts permitidos y orígenes CSRF acotados a la URL de cada ambiente.
- Bloqueo tras 5 contraseñas equivocadas y límite de registros por dirección.
- El concepto que ve el banco nunca incluye el nombre de la persona fallecida.
- Sin datos reales de terceros: la demo usa nombres y teléfonos ficticios (`55 0000 000x`).

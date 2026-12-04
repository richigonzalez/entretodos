# Componentes de terceros

Todo el código de EntreTodos se escribió durante el hackatón y no reutiliza código propio anterior. El primer commit (3 de diciembre de 2026) ya trae la primera versión completa porque se escribió con Claude Code a partir de `SPEC.md`, el plan del 2 de diciembre; el historial muestra cada cambio posterior. Usa estas bibliotecas de código abierto y estos servicios externos:

**Bibliotecas (versiones exactas en `uv.lock`)**

| Componente | Versión | Licencia | Para qué |
| --- | --- | --- | --- |
| Django | 5.2.20 | BSD-3-Clause | Framework web |
| psycopg | 3.3.9 | LGPL-3.0 | Conexión a Postgres |
| dj-database-url | 3.1.2 | BSD-3-Clause | Leer `DATABASE_URL` |
| WhiteNoise | 6.12.0 | MIT | Servir archivos estáticos |
| HTTPX | 0.29.0 | BSD-3-Clause | Cliente HTTP para la API de pey |
| standardwebhooks | 1.4.1 | MIT | Verificar la firma de los webhooks de pey |
| qrcode | 8.2 | BSD | Dibujar el QR de CoDi como SVG |
| fpdf2 | 2.9.0 | LGPL-3.0 | Comprobantes en PDF |
| cryptography | 51.0.1 | Apache-2.0 o BSD-3-Clause | Cifrado Fernet de llaves y celulares |
| htmx | 2.0.11 | 0BSD | Actualizaciones en vivo sin recargar |
| pytest, pytest-django, pytest-cov, Ruff | ver `uv.lock` | MIT / BSD | Pruebas y estilo (solo desarrollo) |

Además vienen, fijadas en `uv.lock`, sus dependencias indirectas, todas de código abierto: Pillow (MIT-CMU), certifi (MPL-2.0), psycopg-binary (LGPL-3.0, incluye libpq y OpenSSL), fonttools, httpcore, h11, anyio, idna, asgiref, sqlparse, cffi, pycparser, typing-extensions y tzdata; y, solo en desarrollo, coverage, pluggy, iniconfig, packaging, Pygments y colorama.

**Tipografías:** Funnel Display y Atkinson Hyperlegible Next, ambas con SIL Open Font License 1.1 (licencias incluidas en `funerals/static/funerals/fonts/`).

**Servicios:** API de pey (cobros CoDi y link de pago), Vercel (hosting, funciones y cron), Neon (Postgres), Resend (correo), GitHub Actions (CI).

**Herramientas:** el código se escribió con ayuda de Claude Code (Anthropic). Usamos uv para las dependencias, `rsvg-convert` (librsvg, LGPL) para generar las imágenes PNG de los correos y pip-audit en el CI.

Las ilustraciones (veladoras, logotipo, imágenes de correo) son propias del proyecto. Los datos de la demo son ficticios: nombres inventados y teléfonos `55 0000 00xx`.

# Seguridad

## Reportar una vulnerabilidad

Escribe a richigonzalezmx@gmail.com con el asunto «Seguridad EntreTodos». No abras un issue público.
Responderemos en menos de 72 horas.

## Cómo protegemos el dinero y los datos

- **EntreTodos nunca toca el dinero.** Cada funeraria conecta su propia cuenta de pey y los pagos
  llegan directo a su banco por CoDi.
- **Solo producción cobra de verdad.** Staging y las copias locales usan un cliente de pey simulado
  (`pey/simulated.py`) aunque tengan una llave guardada, y no aceptan llaves nuevas.
- **Secretos cifrados en la base.** Llaves de pey, secretos de webhook y celulares se guardan con
  Fernet (`funerals/crypto.py`) usando `FIELD_ENCRYPTION_KEY`, con rotación sin pérdida de datos.
- **Webhooks firmados.** Cada funeraria tiene su URL; se verifica la firma (Standard Webhooks), el
  tamaño y la idempotencia por `webhook-id` antes de registrar un pago.
- **Aislamiento por funeraria.** Toda consulta del panel filtra por la funeraria de la sesión; hay
  pruebas que intentan leer y cobrar en servicios ajenos.
- **Sesiones y formularios.** Cookies `Secure`, `HttpOnly` y `SameSite=Lax`; CSRF; HSTS; CSP
  estricta sin estilos ni scripts en línea; `X-Frame-Options: DENY`; hosts permitidos acotados.
- **Fuerza bruta.** Bloqueo de 15 minutos tras 5 contraseñas equivocadas por cuenta (20 por
  dirección), límite de registros por dirección y bloqueo en la verificación de 4 dígitos de la
  familia. Las solicitudes de cobro al celular tienen espera y tope diario.
- **Dependencias.** Versiones exactas en `uv.lock`; CI corre `pip-audit` y Dependabot propone
  actualizaciones cada semana.

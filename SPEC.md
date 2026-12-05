# SPEC — EntreTodos: el gasto funerario dividido entre la familia, cobrado con CoDi (Hackatón México 2026, categoría general)

> **Nota:** este es el documento de planeación que se escribió antes de construir. La implementación final usa Django y htmx en lugar de Rails y Hotwire; el `README.md` describe lo que existe hoy.

> Documento fuente para implementar con Claude Code. Define el **qué** y las **restricciones**; el **cómo** lo decide Claude Code respetando este documento. Si algo contradice la documentación viva de pey (`https://docs.pey.mx/openapi.json`), manda pey y se actualiza este spec.

- **Versión:** 1.0 — 2 dic 2026
- **Owner:** Richi (Representante del proyecto)
- **Nombre de trabajo:** EntreTodos (renombrable). No usar "pey" ni "CoDi" como parte del nombre de producto de forma que parezca oficial; sí "usa CoDi" / "integrado con la API de pey".

---

## 0. Contexto

### 0.1 Problema
En México, cuando alguien fallece, la familia debe pagar el servicio funerario (velación, cremación/inhumación, traslados) en **horas**, casi nunca con el dinero completo a la mano. La práctica real es "la cooperación": hermanos, primos e hijos aportan partes. Hoy eso ocurre por WhatsApp con capturas de transferencias, CLABEs reenviadas, alguien que adelanta todo con tarjeta, errores, malentendidos y fricción con la funeraria, que no puede confirmar el servicio hasta recibir el anticipo.

### 0.2 Solución
Una plataforma para **funerarias** donde el asesor registra el servicio, reparte el monto entre los familiares, y **cada familiar recibe en la app de su banco una solicitud de cobro CoDi por su parte** (o un QR/link). Cada pago llega directo a la cuenta de la funeraria, se registra al instante, el **servicio se confirma solo al cubrir el anticipo**, y la familia ve el avance en una página privada, sin exponer cuánto puso cada quien si no lo desean.

### 0.3 Posicionamiento legal (crítico — no desviarse)
- **Quien cobra es la funeraria** por un servicio que presta (comercio/servicios: permitido). No es colecta, donativo ni fondeo.
- **Cada funeraria conecta su propia API key de pey** (BYO key). EntreTodos **nunca recibe ni custodia dinero** y **nunca registra CLABEs de terceros bajo una key propia** (evita "cobranza a nombre de terceros", prohibida, y "cobrar cuentas que no son del titular de la credencial").
- En la demo del hackatón, la funeraria demo ("Funeraria Demo San Ángel" — ficticia) usa la API key de producción del Representante; los pagos de demo llegan a su propia cuenta.
- Lenguaje en UI: "aportación", "tu parte", "pago del servicio". **Nunca** "donativo", "donación", "colecta", "recaudación".
- La cooperación de personas que no son de la familia (enlace `/cooperar/` y pantalla de la sala, v1.4.0) quedó activa sin interruptor. Decisión del 4 dic 2026, revisada contra los Términos del API de pey (13 oct 2026): sigue siendo el pago del servicio que la funeraria presta, liquidado por SPEI a su propia CLABE (2.3, 3.3); no es una organización recaudando donativos (Anexo C.1); EntreTodos opera la integración en nombre de la funeraria como proveedor tecnológico (3.8). Salvaguardas: nada se cobra por encima del total del servicio salvo el QR abierto de la sala, cuyo excedente se marca para devolver; la UI nunca dice "donativo", "colecta" ni "recaudación".

### 0.4 Criterios del jurado
| Criterio | Peso | Cómo lo cubrimos |
|---|---|---|
| Uso de CoDi + API pey | 30% | Push CoDi por persona (protagonista), QR por persona, link de pago como respaldo; webhooks verificados; conciliación |
| Impacto | 25% | Momento de mayor estrés financiero familiar; funerarias cobran más rápido y sin comisión de tarjeta; ~800k defunciones/año en México (validar cifra INEGI antes de usar en pitch) |
| Ejecución técnica | 15% | Asignación de pagos robusta, idempotencia, tiempo real, seguridad, privacidad |
| Experiencia/diseño | 15% | Mobile-first, sobrio y respetuoso, cero fricción para el familiar (sin cuenta, sin app) |
| Originalidad | 15% | Nadie resuelve la "cooperación funeraria" con cobros CoDi individuales a la cuenta del prestador |

### 0.5 Fechas duras (hora CDMX)
- **10 dic 23:59** — cierra Postulación (crear proyecto en portal pey.build).
- **12 dic 23:59** — cierra Entrega.
- Demo viva hasta **31 ene 2027**.

---

## 1. Alcance

### 1.1 MVP (12 dic)
1. Registro de funeraria + conexión de pey (wizard con prueba de $1).
2. Usuarios staff (dueño, asesor).
3. Alta de servicio funerario con conceptos, total y anticipo requerido.
4. Alta de familiares (aportantes) y coordinador; reparto: partes iguales, montos personalizados, "el resto lo cubre el coordinador".
5. Solicitudes de cobro por aportante: **Push CoDi**, **QR CoDi**, **Link de pago** (CoDi + tarjeta).
6. Página personal del aportante (sin cuenta, por token).
7. Página de avance de la familia (coordinador) con acciones.
8. Panel de la funeraria en tiempo real, con confirmación automática del servicio al cubrir anticipo y estado "Liquidado".
9. Webhooks verificados, asignación de pagos, sobrepagos, reconciliación con pey.
10. Comprobante de aportación PDF (no fiscal) y estado de cuenta del servicio.
11. Notificaciones: email (staff y coordinador), compartir por WhatsApp vía enlaces `wa.me` (sin API de WhatsApp), CoDi push como canal principal de cobro.

### 1.2 Fuera de alcance (roadmap)
- CFDI / facturación electrónica.
- WhatsApp Business API / SMS.
- Planes a previsión / financiamiento / pagos diferidos.
- App nativa.
- Reembolsos automáticos (pey no tiene API de reembolsos).
- Aportaciones abiertas públicas (flag apagado, §6.9).

---

## 2. Actores y roles
| Actor | Autenticación | Puede |
|---|---|---|
| **Dueño de funeraria** (`owner`) | Email + password | Todo lo de asesor + conexión pey, staff, ajustes, reportes |
| **Asesor** (`advisor`) | Email + password | Crear/editar servicios, aportantes, enviar solicitudes, registrar pagos fuera de plataforma |
| **Coordinador familiar** | Link con token secreto (`/f/{token}`) + verificación ligera (últimos 4 dígitos de su celular) | Ver avance, agregar/quitar aportantes, ajustar repartos (si el asesor lo permite), compartir links, cubrir faltante |
| **Aportante** | Link con token secreto (`/a/{token}`) | Ver su parte, pagar por push/QR/link, descargar comprobante |
| **Sistema** | — | Webhooks, jobs, notificaciones |
| **Superadmin** (operador de EntreTodos) | Email + password + flag | Ver funerarias, soporte; **sin** acceso a API keys en claro |

---

## 3. Referencia de la API de pey (verificada 2 dic 2026 — revalidar contra openapi.json antes de codificar)

- **Base:** `https://api.pey.mx` (solo producción; **sin sandbox**; probar con montos de $0.01–$1.00 MXN).
- **Auth:** `Authorization: Bearer <api-key>` (por funeraria).

| Método | Path | Uso | Notas |
|---|---|---|---|
| POST | `/codi/pn` | **Push CoDi** al celular | `amount` (>0, ≤1,000,000), `phoneNumber` (10 dígitos exactos), `concept`, `expiration` (mín 360 s, default 360), `numRef` (≤7 dígitos), `metadata` (≤50 pares, llaves ≤40, valores escalares ≤500). Resp. `{transactionId, codiId}` |
| POST | `/codi/qr` | **QR CoDi** | `amount` (≥0; **0 = pagador captura el monto**), `concept` (≤40), `expiration` (0 = sin expiración; si se envía, mín 360), `numRef`, `generateImage`, `metadata`. Resp. 201 `{id, qrString, qrImage}` |
| POST | `/payment-link/create` | **Link hospedado** (CoDi, tarjeta, Apple/Google Pay) | `amount`, `successUrl`, `backUrl` (HTTPS), `clientReferenceId` (≤255), `metadata`, `hasTip`, `isMultiplePayments`. Resp. `{id, url}` |
| GET | `/payment-link/{id}` | Estado link | `status` PENDING/PROCESSING/PAID/PARTIAL, `remainingAmount`, `transactions[]` |
| GET | `/transaction/{id}` | Estado transacción | `status` PENDING/PAID, `paymentMethod` CARD/CODI, `payableType`, `payableId`, `amountBreakdown{base,tip,fee}`, `datePaid` |
| GET | `/transaction/api-key` | Listar transacciones (80/pág, `nextToken`) | Validar key y conciliar |
| GET | `/transaction/codi/qr/{id}` | Pagos de un QR (20/pág) | Resync de QR |

**Webhooks** (uno por API key, se configura en `portal.pey.mx/developers`; firma **Standard Webhooks**; `webhook-id` = llave de idempotencia; verificar con body crudo; reintentos/orden no documentados):
- `codi.pn.payment_received` — `{transactionId, apiKeyId, bankAccountId?, amount, concept, numRef, datePaid, metadata{clabe, bankCode, accountType, description, trackingKey, externalMetadata{...nuestra metadata...}}}`
- `codi.qr.payment_received` — igual + `codiQrId`.
- `payment_link.status_updated` — `{paymentLinkId, status, clientReferenceId, remainingAmount, transactions[{transactionId, paymentMethod, datePaid, amount, amountBreakdown{base,tip,fee}, applicationFee, metadata}]}`

**Comportamientos que condicionan el diseño:**
1. El push **solo notifica pago**; no hay evento de rechazo ni expiración → expirar localmente y permitir reenvío.
2. Un QR **puede pagarse varias veces** mientras no expire → cada aportante puede pagar de más → manejar excedentes.
3. La metadata enviada vuelve en `metadata.externalMetadata` → correlación.
4. El push requiere que el familiar tenga **CoDi activado en su app bancaria**; si no, no le llega → siempre ofrecer QR y link como alternativa.
5. Sin reembolsos ni cancelación por API.
6. Errores `{error:{message,type,requestId}}`; 429 `CALL_LIMIT_REACHED`; 503 `SERVICE_UNAVAILABLE`.

---

## 4. Modelo de dominio

### 4.1 Entidades
**FuneralHome** (funeraria / tenant)
- `name`, `legal_name`, `rfc` (opcional), `phone`, `email`, `address`, `logo`, `brand_color`
- `pey_api_key` (cifrado), `pey_webhook_secret` (cifrado), `webhook_token` (para URL `/webhooks/pey/{webhook_token}`), `pey_status` (`not_connected|unverified|connected|error`), `last_webhook_at`
- Defaults: `default_deposit_pct` (30), `push_expiration_minutes` (30), `qr_expiration_hours` (72), `allow_coordinator_edit_shares` (true), `card_payments_enabled` (true)
- `time_zone` (default `America/Mexico_City`)

**User** (staff): `funeral_home_id`, `name`, `email`, `password_digest`, `role` (`owner|advisor`), `last_sign_in_at`.

**FuneralService** (servicio)
- `funeral_home_id`, `folio` (secuencial por funeraria, p. ej. `SA-2026-0042`), `advisor_id`
- Difunto: `deceased_name`, `deceased_photo` (opcional), `date_of_death` (opcional)
- Logística (opcional, se muestra a la familia): `service_type` (`cremacion|inhumacion|traslado|otro`), `wake_location`, `wake_starts_at`, `ceremony_location`, `ceremony_at`, `notes_for_family`
- Económico: `total_cents` (derivado de líneas), `deposit_required_cents` (derivado de % o manual), `payment_deadline_at`
- Privacidad: `show_contributor_names_to_family` (default true), `show_contributor_amounts_to_family` (default false)
- `status`: ver 4.2
- `family_token` (coordinador), `public_slug` (solo si flag de aportaciones abiertas)

**ServiceLineItem**: `description`, `quantity`, `unit_price_cents`, `kind` (`paquete|extra|descuento`). Total = Σ; descuentos negativos; total > 0.

**Contributor** (familiar/aportante)
- `funeral_service_id`, `name`, `relationship` (texto libre: "Hija", "Primo"…), `phone` (10 dígitos, cifrado), `phone_last4`, `email` (opcional)
- `role` (`coordinator|contributor`) — exactamente 1 coordinador por servicio
- `share_cents` (lo que le toca), `share_mode` (`equal|custom|remainder`)
- `token` (≥128 bits), `status` derivado: `pending|requested|partially_paid|paid|overpaid|excused`
- `excused` = el coordinador lo libera de su parte (se redistribuye)

**PaymentRequest** (solicitud de cobro enviada a pey)
- `funeral_service_id`, `contributor_id` (nullable para cobros del servicio sin persona), `channel` (`codi_push|codi_qr|payment_link`), `amount_cents` (0 permitido solo en QR abierto), `concept`, `num_ref`, `expires_at`
- pey: `pey_transaction_id` (push), `pey_codi_id` (push), `pey_qr_id`, `qr_string`, `pey_payment_link_id`, `payment_link_url`
- `status` (`creating|pending|paid|expired|superseded|failed`), `error_type`, `error_message`, `created_by` (user/coordinator/contributor/system)

**Payment** (dinero efectivamente recibido)
- `funeral_service_id`, `contributor_id` (nullable), `payment_request_id` (nullable para huérfanos/manuales)
- `source` (`pey_webhook|pey_reconciliation|manual`), `pey_transaction_id` (único, nullable si manual), `method` (`codi|card|cash|transfer_other`)
- `amount_cents` (bruto), `fee_cents`, `net_cents`, `paid_at`, `tracking_key`, `num_ref`, `payer_bank_code`
- `allocation`: `applied_to_contributor_cents`, `excess_cents`
- `recorded_by_user_id` (manual), `receipt_number`

**WebhookEvent**: `funeral_home_id`, `webhook_id` (único), `event_type`, `payload` (jsonb, cifrado), `received_at`, `processed_at`, `error`.

**Activity** (timeline/auditoría): `funeral_service_id`, `actor_type`, `actor_id`, `action`, `data` (jsonb), `created_at`. Inmutable.

### 4.2 Estados del servicio
```
draft ──(se envía la 1a solicitud)──▶ collecting
collecting ──(pagado ≥ anticipo)──▶ confirmed       (evento clave: "Servicio confirmado")
confirmed ──(pagado ≥ total)──────▶ settled          ("Liquidado")
collecting/confirmed ──(deadline vencida sin anticipo)──▶ flag overdue (no cambia estado; alerta)
cualquier estado no settled ──(acción staff)──▶ cancelled
```
- `paid_cents` = Σ `Payment.amount_cents` (bruto) — para cobertura del servicio se usa **base** (sin propinas ni fees; con link de tarjeta el fee lo paga el pagador según pey → validar con `amountBreakdown`).
- Las transiciones se recalculan en una sola transacción DB con lock de fila del servicio (`SELECT ... FOR UPDATE`) cada vez que entra un pago o cambia el total.
- Si el total baja por edición y `paid ≥ total` → `settled` y el excedente queda como `excess` a devolver manualmente.

### 4.3 Reglas de reparto
- **Partes iguales:** `floor(total_pendiente_de_asignar / n)` por persona; los centavos sobrantes van al **coordinador**.
- **Personalizado:** montos manuales; validar Σ shares == total (mostrar diferencia en vivo; permitir guardar con diferencia solo si existe un aportante en modo `remainder`).
- **Remainder:** una persona (por defecto el coordinador) absorbe `total − Σ otros`. Solo una por servicio. No puede quedar negativo.
- **Excusar aportante:** su parte no pagada se redistribuye según la opción elegida: (a) al coordinador, (b) igual entre los no excusados que no han pagado completo.
- **Cambiar el total** (agregar un extra): recalcular shares de quienes no han pagado completo según su modo; mostrar vista previa "antes/después" y requerir confirmación; registrar en Activity.
- Un aportante que ya pagó completo no ve cambios en su parte salvo confirmación explícita del asesor.

### 4.4 Asignación de pagos (allocation)
Al registrar un Payment:
1. Si viene con `contributor_id` (por `externalMetadata.contributor_id` o por su PaymentRequest): aplica hasta cubrir `share_cents − ya_pagado`; lo que sobre → `excess_cents` del servicio.
2. Sin aportante (QR abierto / huérfano): todo va al servicio como "aportación sin asignar" y aparece en panel para **asignar manualmente** a un aportante (opcional).
3. El servicio usa **todo** lo recibido (incluido excedente) para cubrir anticipo/total. Un excedente de un aportante **reduce el faltante global** pero no reduce automáticamente la parte de otros; el coordinador puede "aplicar excedente" redistribuyendo (acción explícita).
4. Si Σ pagos > total → `overpaid_cents` del servicio, alerta a funeraria: "Devolver $X manualmente a {nombre}" con datos disponibles (clave de rastreo, banco).

---

## 5. Flujos

### 5.1 Onboarding de funeraria
1. Registro: nombre comercial, email del dueño, password, teléfono. Aceptar términos y aviso de privacidad.
2. Wizard pey:
   - Paso 1: requisitos (cuenta pey en producción, CLABE activa en CoDi) y link al portal.
   - Paso 2: pegar **API key** → validar con `GET /transaction/api-key` → guardar cifrada.
   - Paso 3: mostrar **URL de webhook** (`https://{host}/webhooks/pey/{webhook_token}`) con botón copiar e instrucciones ("Una API key admite un solo webhook; crea una key exclusiva para EntreTodos") → pegar **secret**.
   - Paso 4: **Prueba de $1.00** — mostrar QR, el dueño lo paga desde su app; esperar webhook (Turbo Stream) → ✔ "Conexión verificada". Si en 3 min no llega: checklist de diagnóstico + link a Webhook Logs del portal. Omitible, pero el estado queda `unverified` con banner.
3. Configurar defaults (anticipo %, expiraciones, branding: logo y color).
4. Invitar asesores por email.

### 5.2 Crear servicio (asesor, desde celular o escritorio, < 2 min)
1. "Nuevo servicio" → datos del difunto (nombre obligatorio; resto opcional).
2. Conceptos: elegir de un **catálogo de paquetes de la funeraria** (CRUD simple en ajustes: nombre, descripción, precio) + extras ad hoc → total.
3. Anticipo requerido (default % de la funeraria, editable en $ o %), fecha límite (default +24 h).
4. Coordinador: nombre, parentesco, celular.
5. Aportantes: agregar filas (nombre, parentesco, celular, email opcional) — también "Pegar lista" (una persona por línea: `Nombre, 6141234567`) para velocidad.
6. Reparto: Iguales (default) / Personalizado / con Remainder → vista previa con montos por persona.
7. Revisión → "Enviar solicitudes".
   - Opción por aportante: **Push CoDi ahora** (default si hay celular), o **Solo generar link** (el coordinador lo comparte).
8. Resultado: pantalla del servicio con estado de cada solicitud y botones "Compartir por WhatsApp" por aportante (`https://wa.me/52{phone}?text=...` con mensaje respetuoso precargado + link personal). El teléfono va en el path de wa.me, permitido; **nunca** datos personales en query strings propias.

Plantilla de mensaje WhatsApp (editable por funeraria):
> "Hola {nombre}. Te escribimos de {funeraria} en relación con el servicio de {difunto}. La familia acordó dividir el costo; tu parte es de ${monto}. Puedes pagarla aquí de forma segura con la app de tu banco: {link}. Gracias."

### 5.3 Push CoDi (canal principal)
1. Crear `PaymentRequest(channel: codi_push)` → `POST /codi/pn` con:
   - `amount` = saldo pendiente de su parte (no la parte completa si ya abonó).
   - `phoneNumber` = celular 10 dígitos.
   - `concept` = `"{Funeraria corta} Serv {folio}"` ≤40 chars (sin nombre del difunto por privacidad en estados de cuenta; configurable).
   - `expiration` = `push_expiration_minutes × 60` (mín 360). Validar en F0 el máximo aceptado; si pey rechaza, usar el máximo válido.
   - `numRef` = 7 dígitos derivados del id del PaymentRequest (estable, único por funeraria en ventana razonable).
   - `metadata` = `{et_home, et_service, et_contributor, et_request}` (ids opacos, sin datos personales).
2. UI: "Solicitud enviada a 614••••567. Pídele que abra la app de su banco → CoDi." Countdown.
3. Si expira sin pago (job): `expired` + botón "Reenviar" y sugerencia "¿No le llegó? Puede que no tenga CoDi activo. Comparte su link para pagar con QR o tarjeta."
4. **Anti-spam:** máximo 3 push por aportante cada 24 h y mínimo 10 min entre envíos (las reglas prohíben cobros no solicitados). Reenvíos solo por acción humana (asesor, coordinador o el propio aportante); **no** hay reenvío automático.
5. Al generar una nueva solicitud para el mismo aportante, las anteriores `pending` pasan a `superseded` (si luego se pagan → excedente).

### 5.4 Página del aportante `/a/{token}` (móvil primero, sin login)
- Encabezado sobrio: logo de la funeraria, "Servicio de {difunto}" (+ foto si existe), mensaje de la familia (opcional).
- Bloque "Tu parte": monto pendiente grande, estado (pendiente / pagado ✔ / pagado parcialmente).
- Acciones:
  1. **"Recibir solicitud en la app de mi banco"** → confirma su celular (prellenado enmascarado; puede cambiarlo) → push → pantalla de espera con countdown y polling/Turbo.
  2. **"Pagar con QR"** (para pagar desde otro dispositivo, p. ej. abrir en compu y escanear con el cel): QR de **monto fijo** = pendiente, expiración `qr_expiration_hours`.
  3. **"Pagar con tarjeta"** (si la funeraria lo habilita) → link de pago pey (`clientReferenceId = payment_request_id`), `successUrl` = `/a/{token}/gracias`, `backUrl` = `/a/{token}`. Aviso: "Puede incluir comisión".
  4. "¿Quieres aportar una cantidad distinta?" (si el asesor lo permite): campo de monto → push o QR con ese monto.
- Detalle del servicio (velación, horario, dirección con link a mapa) si se capturó.
- Tras pago: "Gracias, {nombre}. Recibimos ${monto}." Clave de rastreo, botón **"Descargar comprobante"** (PDF).
- Nunca mostrar montos de otros aportantes en esta página.
- Funciona sin JS (QR estático + botón "Ya pagué, actualizar").

### 5.5 Página del coordinador `/f/{token}`
- Verificación ligera: últimos 4 dígitos de su celular (rate limit 5 intentos/15 min; bloqueo temporal). Cookie de sesión 30 días.
- Avance: barra a **anticipo** (con marcador) y a **total**; textos: "Faltan $X para confirmar el servicio" / "Servicio confirmado ✔" / "Liquidado ✔".
- Lista de aportantes: nombre, parentesco, estado (y monto si `show_contributor_amounts_to_family`), botones: Compartir por WhatsApp, Copiar link, Reenviar solicitud CoDi, Excusar.
- Acciones: Agregar aportante, Ajustar reparto (si permitido), **"Cubrir lo que falta"** (genera push/QR/link al coordinador por el faltante total), Aplicar excedente.
- Detalles del servicio y contacto del asesor (botón llamar/WhatsApp).
- Actualización en vivo (Turbo Streams).

### 5.6 Panel de funeraria
- **Inicio:** tarjetas: servicios en cobro, por confirmar (anticipo pendiente) con deadline más cercano, cobrado hoy, por cobrar total. Feed en vivo de pagos ("Ana (Hija) pagó $3,000 — Servicio SA-0042").
- **Lista de servicios:** filtros por estado, asesor, fechas; búsqueda por folio/difunto/aportante.
- **Detalle del servicio:** encabezado con estado + barras; tabla de aportantes (parte, pagado, pendiente, estado, último intento, canal); timeline (Activity); pagos (con clave de rastreo, método, fee); acciones: editar conceptos/total, reenviar a todos los pendientes (respeta anti-spam), registrar pago manual (efectivo/transferencia fuera de plataforma, con referencia y quién registró), cancelar servicio, descargar **estado de cuenta PDF**, ver/copiar link del coordinador.
- **Notificación clave:** al pasar a `confirmed` → banner + sonido opcional en panel, email al asesor y al dueño ("Servicio SA-0042 confirmado: anticipo cubierto $7,200 de $24,000"), email al coordinador si tiene email.
- **Conciliación:** rango de fechas → `GET /transaction/api-key` paginado vs Payments: conciliado / pago en pey sin registro (botón "Importar y asignar") / pago registrado sin transacción pey (solo manuales esperados). Export CSV.
- **Ajustes:** datos, branding, catálogo de paquetes, defaults, plantilla WhatsApp, staff, conexión pey (estado, último webhook, reconectar, rotar secret).

### 5.7 Recepción de webhooks
1. `POST /webhooks/pey/{webhook_token}` (sin CSRF, raw body).
2. Resolver funeraria por token; si no existe → 404.
3. Verificar firma con gem oficial `standardwebhooks` y el secret de esa funeraria; falla → 401 + log + contador.
4. Insert `WebhookEvent` con `webhook_id` único (constraint DB); duplicado → 200.
5. Encolar job `ProcessPeyEventJob` y responder **200 en < 500 ms**.
6. Job:
   - Validar `apiKeyId` si es consistente con la funeraria.
   - Correlacionar por `externalMetadata.et_request` → PaymentRequest; fallbacks: `pey_transaction_id` (push), `codiQrId` (QR), `paymentLinkId`/`clientReferenceId` (link).
   - Para `payment_link.status_updated`: crear un Payment por cada `transactions[]` nuevo (único por `transactionId`); `fee` y `applicationFee` registrados.
   - Crear `Payment` (constraint único `pey_transaction_id`), allocation (§4.4), recalcular servicio (§4.2) con lock, Activity, broadcasts Turbo (panel, coordinador, aportante), emails.
   - Sin correlación → Payment huérfano en la funeraria (asignable manualmente) + alerta.

### 5.8 Jobs programados
| Job | Frecuencia | Acción |
|---|---|---|
| `ExpirePaymentRequestsJob` | cada 1 min | `pending` con `expires_at + 60 s < now` → resync (`GET /transaction/{id}` push; `GET /transaction/codi/qr/{id}` QR; `GET /payment-link/{id}` link) → si no pagado, `expired` + broadcast |
| `ReconcileRecentJob` | cada 10 min por funeraria conectada | Últimas 2 h de `GET /transaction/api-key`; importa pagos perdidos (`source: pey_reconciliation`) |
| `DeadlineAlertsJob` | cada 15 min | Servicios `collecting` con deadline en < 3 h o vencida → email asesor + badge |
| `WebhookHealthJob` | cada hora | Funeraria con solicitudes pagadas por reconciliación pero sin webhooks recientes → banner "Revisa tu webhook" |

### 5.9 Comprobantes
- **Comprobante de aportación** (por Payment): logo funeraria, folio de servicio, nombre del aportante, monto, fecha/hora, método, clave de rastreo, número de comprobante, leyenda: "Este comprobante no es un CFDI. Solicita tu factura a {funeraria}."
- **Estado de cuenta del servicio** (staff y coordinador): conceptos, total, pagos (nombres según privacidad), saldo, excedentes.
- Generados en servidor (Prawn), descargables; URL firmada/expirable.

---

## 6. Requisitos funcionales detallados (resumen numerado para trazabilidad)

**RF-01** Registro de funeraria con dueño. **RF-02** Wizard pey con validación de key, webhook y prueba $1. **RF-03** CRUD de staff con roles. **RF-04** Catálogo de paquetes. **RF-05** Alta/edición de servicio con líneas, total, anticipo, deadline, logística. **RF-06** Aportantes con alta rápida (pegar lista), exactamente 1 coordinador. **RF-07** Repartos igual/personalizado/remainder con centavos al coordinador. **RF-08** Excusar y redistribuir. **RF-09** Cambio de total con vista previa y recálculo. **RF-10** Push CoDi por aportante con anti-spam. **RF-11** QR por aportante (monto fijo) y QR abierto (monto 0) bajo permiso. **RF-12** Link de pago con tarjeta (toggle). **RF-13** Página aportante sin login. **RF-14** Página coordinador con verificación de 4 dígitos. **RF-15** Panel en tiempo real. **RF-16** Webhooks verificados e idempotentes. **RF-17** Allocation y excedentes. **RF-18** Confirmación automática del servicio y liquidación. **RF-19** Pagos manuales. **RF-20** Conciliación + import de huérfanos. **RF-21** Comprobantes y estado de cuenta PDF. **RF-22** Emails transaccionales. **RF-23** Compartir por WhatsApp (`wa.me`). **RF-24** Activity log inmutable. **RF-25** Expiración local y resync. **RF-26** Alertas de deadline y salud de webhook. **RF-27** Cancelar servicio (solicitudes pendientes → `superseded`; pagos ya recibidos quedan como excedente a devolver). **RF-28** Datos demo: seed de funeraria ficticia y servicio de ejemplo.

### 6.9 Aportaciones abiertas (reemplazado en v1.4.0 por la cooperación de personas de fuera, ver §0.3)
Página pública `/m/{slug}` tipo esquela digital (nombre, foto, horarios de velación) con "Apoyar a la familia con el servicio" → QR abierto (monto lo captura el pagador) o link con monto elegido; el aportante escribe su nombre (opcional) y mensaje. Solo se habilita si legal@pey.mx confirma por escrito que es pago por servicio y no fondeo/donativo. Implementar detrás de `Flipper`/flag simple; no mostrar en demo si no hay confirmación.

---

## 7. Requisitos no funcionales

| Área | Requisito |
|---|---|
| **Tono/UX** | Sobrio, cálido, respetuoso. Paleta neutra (grises cálidos, un acento de la marca de la funeraria). **Sin** emojis, confeti, gamificación, rankings de quién aportó más ni colores de "alerta" agresivos con la familia. Microcopy en es-MX, trato de "tú" (configurable a "usted" por funeraria) |
| **Mobile-first** | Diseñar a 360 px; las páginas de familia/aportante son 95% móvil. Botones ≥ 48 px. Fuente base ≥ 17 px (usuarios mayores) |
| **Accesibilidad** | WCAG 2.1 AA; `aria-live` en cambios de pago; contraste; navegación por teclado en panel |
| **Rendimiento** | Páginas de familia: LCP < 2.0 s en 4G, JS < 60 KB gzip (Hotwire, sin SPA). Panel: < 300 ms server time p95 |
| **Tiempo real** | Del webhook a la UI actualizada < 3 s p95 (Turbo Streams sobre Action Cable / Solid Cable) |
| **Consistencia de dinero** | Montos en **centavos enteros** (`bigint`); conversión a decimal solo en el borde con pey (`BigDecimal`, 2 decimales). Recalcular servicio con lock de fila. Constraints únicos: `payments.pey_transaction_id`, `webhook_events.webhook_id` |
| **Idempotencia** | Webhooks por `webhook-id` y `transactionId`; creación de solicitudes con idempotency key interna por (contributor, monto, ventana 10 s) para evitar doble tap |
| **Seguridad** | Rails 8 auth (bcrypt) + rate limiting de login; Active Record Encryption para `pey_api_key`, `pey_webhook_secret`, `phone`; tokens `SecureRandom.urlsafe_base64(24)`; `rack-attack` (login, verificación 4 dígitos, envío de push, endpoints públicos); CSP estricta; HSTS; cookies `Secure/HttpOnly/SameSite=Lax`; multi-tenancy obligatoria en todas las queries (scope por `funeral_home`, tests que lo verifiquen); Brakeman y bundler-audit limpios en CI |
| **Privacidad** | LFPDPPP: aviso de privacidad (funeraria = responsable; EntreTodos = encargado), datos mínimos, finalidad clara. Teléfonos cifrados y enmascarados en UI salvo staff. No indexar páginas por token (`noindex`, `robots.txt`). No PII en URLs propias ni logs (filtrar params). Retención: payloads de webhooks 90 días; servicios 5 años (contable) con opción de anonimizar aportantes |
| **Datos de demo** | Solo datos ficticios o propios del equipo (regla del hackatón: nada de teléfonos/CLABEs reales de terceros en demo, video o repo) |
| **Observabilidad** | Logs JSON (lograge), Sentry para errores, métricas básicas (pagos/hora, webhooks inválidos, solicitudes expiradas, latencia pey) en logs estructurados; `/up` health check |
| **Resiliencia pey** | Timeouts 8 s; reintentos con backoff+jitter en 429/5xx (máx 3) para lecturas; para **creación** de push/QR no reintentar a ciegas tras timeout (riesgo de doble cobro): marcar `failed` con opción manual de reintento |
| **Disponibilidad** | 1 web + 1 worker; reconciliación cubre webhooks perdidos durante caídas |
| **i18n** | `es-MX` completo; estructura lista para `en` |
| **Zona horaria** | Por funeraria, default `America/Mexico_City`; todas las fechas mostradas en local |
| **Costo** | < USD 30/mes en demo |

---

## 8. Stack y despliegue (decisión)
- **Ruby on Rails 8.x**, Ruby 3.3+, **PostgreSQL 16**, **Hotwire** (Turbo + Stimulus), **Tailwind CSS**, **Solid Queue** (jobs + recurring), **Solid Cable** (Action Cable), Propshaft, importmap.
- Gems: `standardwebhooks` (verificación), `faraday` o `httpx` (cliente pey), `rqrcode` (render QR desde `qrString` si `qrImage` es null), `prawn` + `prawn-table` (PDF), `rack-attack`, `lograge`, `sentry-ruby/sentry-rails`, `pagy`. Tests: RSpec o Minitest (Claude Code elige; preferencia Minitest por defaults Rails 8), `webmock`, `capybara` + Cuprite/Selenium para system tests.
- Email: Postmark o Resend vía ActionMailer (SMTP); en demo puede ir a un dominio propio.
- **Hosting:** Render (Web Service + Background Worker + Postgres) con HTTPS automático, o Kamal en un VPS si Richi lo prefiere. Dominio opcional; el webhook requiere HTTPS público.
- **Cliente pey** como servicio aislado (`app/services/pey/client.rb`) con métodos `create_push`, `create_qr`, `create_payment_link`, `get_payment_link`, `get_transaction`, `list_transactions`, `qr_transactions`, mapeo de errores a excepciones propias (`Pey::InvalidKey`, `Pey::RateLimited`, `Pey::Unavailable`, `Pey::InvalidParameter`).

---

## 9. Contratos internos clave

### 9.1 Rutas
```
# Staff
GET  /                         -> dashboard
resources :funeral_services (index, new, create, show, edit, update)
  POST /funeral_services/:id/send_requests
  POST /funeral_services/:id/cancel
  resources :contributors (create, update, destroy)
    POST /contributors/:id/push        # reenviar push
    POST /contributors/:id/excuse
  resources :payments, only: [:create]  # manual
  GET  /funeral_services/:id/statement.pdf
GET  /reconciliation
GET/PATCH /settings, /settings/pey, /settings/packages, /settings/staff
# Familia
GET  /f/:token                  POST /f/:token/verify
POST /f/:token/contributors     PATCH /f/:token/shares   POST /f/:token/cover_remaining
# Aportante
GET  /a/:token                  POST /a/:token/push   POST /a/:token/qr   POST /a/:token/link
GET  /a/:token/gracias          GET /a/:token/receipts/:payment_id.pdf
# Webhook
POST /webhooks/pey/:webhook_token
GET  /up
```

### 9.2 Metadata enviada a pey (sin PII)
`{ "et_home": "<funeral_home_id>", "et_service": "<service_id>", "et_contributor": "<contributor_id|null>", "et_request": "<payment_request_id>", "et_env": "prod|demo" }`

### 9.3 Broadcasts Turbo
- Canal `funeral_home_{id}` (panel), `service_{id}_family` (coordinador), `contributor_{id}` (aportante). Ningún canal de familia/aportante recibe datos de otra funeraria o servicio (tests).

---

## 10. Pruebas
- **Unit/model:** reparto (iguales con centavos, personalizado, remainder, excusar, cambio de total), allocation (exacto, parcial, sobrepago, huérfano), transiciones de servicio, numRef, concepto ≤40.
- **Webhooks:** fixtures con payloads documentados de los 3 tipos; firma válida/inválida/replay; duplicados por `webhook-id` y por `transactionId`; desorden (link PARTIAL después de PAID); pago tras `superseded`/`expired`.
- **Cliente pey:** webmock para 201/200/400/409/429/500/503; timeouts sin reintento en creación.
- **Multi-tenant:** un usuario de funeraria A no ve nada de B (requests, canales, PDFs).
- **System tests:** asesor crea servicio y envía solicitudes; aportante paga (simulando webhook) y el panel se actualiza; coordinador cubre faltante; servicio pasa a confirmado y liquidado.
- **E2E real (manual, documentado en `docs/TESTING.md`):** con la key de producción y montos de $1: push pagado, QR pagado dos veces, link con tarjeta, push expirado + reenvío, confirmación automática.
- CI (GitHub Actions): tests, rubocop (rails-omakase), brakeman, bundler-audit.

---

## 11. Guion de demo (video ≤ 3 min)
1. (0:00–0:20) Problema en una frase + pantalla del panel de la "Funeraria Demo San Ángel".
2. (0:20–0:55) Asesor crea servicio desde el celular: paquete cremación $24,000 (para demo, montos reales pequeños: total $40.00, anticipo 30% = $12.00), coordinador + 3 familiares (teléfonos del equipo), reparto igual → "Enviar".
3. (0:55–1:40) Pantalla dividida: celular de un "familiar" recibe la solicitud CoDi en su app bancaria → paga → en < 3 s el panel muestra el pago y la página del coordinador avanza. Segundo familiar paga con QR desde otro celular. **"Servicio confirmado"** aparece solo (anticipo cubierto) + email al asesor.
4. (1:40–2:15) Tercer familiar no tiene CoDi → el coordinador le comparte su link por WhatsApp → paga con tarjeta vía link de pago. Coordinador pulsa "Cubrir lo que falta" → push → pagado → **Liquidado**.
5. (2:15–2:40) Comprobante PDF del familiar, estado de cuenta, conciliación contra pey sin diferencias.
6. (2:40–3:00) Cierre: impacto (cobro en minutos, sin comisiones CoDi, sin custodiar dinero), cómo usa la API de pey (push, QR, link, webhooks, conciliación).

---

## 12. Plan sugerido para Claude Code
| Fase | Fecha | Entregable | Done cuando |
|---|---|---|---|
| F0 | 3 dic | Rails app, auth, modelos base, cliente pey, script que crea push de $1 a tu cel y recibe webhook (ngrok o Render) | Webhook real verificado y guardado |
| F1 | 4–5 dic | Servicio + aportantes + repartos + solicitudes push/QR/link + webhooks + allocation + estados | Tests verdes; flujo real con 2 celulares |
| F2 | 6 dic | Páginas aportante y coordinador, Turbo en vivo, WhatsApp share | Flujo de demo completo en móvil |
| F3 | 7 dic | Panel, conciliación, PDFs, emails, jobs | Todos los RF salvo 6.9 |
| F4 | 8 dic | Pulido UX/tono, accesibilidad, seguridad (rack-attack, CSP), seeds demo, deploy final | Checklist NFR |
| F5 | 9 dic | Video, textos, TESTING.md → **Postular antes del 10 dic 23:59** | Postulación hecha |
| F6 | 10–12 dic | Buffer y pulido | Entrega cerrada |

Instrucciones para Claude Code:
- Leer `https://docs.pey.mx/openapi.json` completo (≈150 KB, por partes) antes de escribir el cliente pey; ajustar §3 si difiere y documentarlo.
- Orden: dominio (reparto/allocation/estados) con tests → cliente pey → webhooks → UI staff → UI familia → jobs → PDFs → pulido.
- Integración real con pey en la demo (las integraciones simuladas no califican).
- Secretos solo por credenciales de Rails/variables de entorno; nunca en el repo.

---

## 13. Preguntas abiertas (enviar a pey/legal antes del 10 dic)
1. **legal@pey.mx:** confirmar que una funeraria cobrando su servicio dividido entre familiares (cada uno paga su parte a la cuenta de la funeraria) es comercio permitido, y si la función de "aportaciones abiertas" desde una esquela pública se considera fondeo/donativo.
2. ¿Expiración máxima en `/codi/pn`? (queremos 30 min–24 h).
3. ¿Eventos de rechazo/expiración de push en roadmap? ¿Política de reintentos de webhooks?
4. ¿Límites de rate por key?
5. Semántica exacta de `isMultiplePayments` y `PARTIAL` en links (posible uso futuro: un solo link para todo el servicio).

## 14. Entregables del hackatón (checklist)
- [ ] Proyecto creado en portal antes del 10 dic 23:59 (separado de Cobralo).
- [ ] **API key de pey dedicada a este proyecto** (las credenciales no pueden usarse en otro proyecto; además un webhook por key).
- [ ] Descripción ≤500 palabras explicando el uso de la API de pey.
- [ ] Demo pública: URL + usuario asesor de prueba + un servicio de ejemplo con links de coordinador y aportante para que el jurado pruebe (montos de $1).
- [ ] Video ≤3 min (§11) mostrando cobro CoDi completo y la reacción del sistema.
- [ ] Repo con acceso para la cuenta indicada por el portal.
- [ ] Declaración de componentes previos/terceros (Rails, gems) — sin código previo propio.
- [ ] Instrucciones de prueba ≤1000 palabras.
- [ ] Sin datos reales de terceros en demo, video y repo.
- [ ] Nombre sin "pey"/"CoDi" implicando oficialidad; sin sugerir aval de pey/Banxico.

## 15. Supuestos
- Las funerarias tienen (o pueden obtener) cuenta pey en producción con CLABE activa en CoDi.
- La mayoría de los familiares tiene app bancaria con CoDi; para quien no, QR desde otro dispositivo o tarjeta vía link.
- `externalMetadata` refleja la metadata enviada (confirmado por ejemplos de la doc).
- Si una suposición falla en F0–F1, Claude Code documenta y ajusta sin cambiar las reglas de §0.3 (legal) ni §4 (dinero).

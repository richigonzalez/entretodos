# Cómo probar EntreTodos

**Demo:** https://entretodos-psi.vercel.app
**Panel de la funeraria:** https://entretodos-psi.vercel.app/entrar/ con `demo@entretodos.mx` y la contraseña `[CONTRASEÑA DEMO]`.
**Código:** https://github.com/richigonzalez/entretodos (la cuenta del portal tiene acceso).

Todo corre en producción con la API real de pey. Los servicios de la funeraria demo usan nombres y teléfonos ficticios y tienen los cobros apagados, salvo uno: **el servicio del jurado, donde cada parte es de $1.00 y se cobra de verdad con CoDi.** Ese peso queda en la cuenta de la funeraria demo en pey.

## 1. Abre el panel (1 minuto, en computadora)

1. Entra con la cuenta demo. El inicio resume lo que falta por cobrar y lo cobrado en el mes.
2. Abre el servicio de **Rosario Quintero Ávila**, el del jurado, y déjalo abierto. Cuando pagues en el paso 2, tu pago aparecerá aquí sin recargar: la veladora, la barra, el estado, «Pagos recibidos» y «Movimientos».

## 2. Paga $1.00 como familiar (3 minutos, desde el celular)

1. Abre https://entretodos-psi.vercel.app/f/jurado/ . Es la página de quien coordina, Ofelia Ramos: doce veladoras y la barra de avance con la marca del anticipo.
2. Elige a alguien que siga «Pendiente». Pulsa «Copiar enlace» en su fila y ábrelo, o escribe `https://entretodos-psi.vercel.app/a/jurado-N/`, donde N es su lugar en la lista, del 2 al 12. La parte de Ofelia se paga con «Pagar mi parte».
3. Paga de cualquiera de estas dos formas:
   - **Solicitud al celular:** escribe tu número de 10 dígitos y pulsa «Pagar desde mi app del banco». Te llega una solicitud de cobro CoDi en la app de tu banco; autorízala.
   - **Código QR:** pulsa «Mostrar código QR» y escanéalo desde la sección CoDi de la app de tu banco en otro teléfono, o toma una captura y súbela en esa misma sección.
4. Deja la página abierta: se actualiza sola. En segundos la veladora se enciende y aparece «Gracias, [nombre]». «Descargar comprobante» abre el PDF con la clave de rastreo.
5. Mira la computadora: el pago ya está en el panel. `/f/jurado/` también se actualiza sola. Con el pago número 4 se cubre el anticipo de 30 % y la página dice «Anticipo cubierto: el servicio está confirmado»; con el 12, «El servicio quedó liquidado». Quince minutos después de liquidarse, los mismos enlaces abren una ronda nueva, así que siempre habrá partes pendientes.

Si tu banco no tiene CoDi activado, actívalo en su app o paga con el QR desde otro teléfono.

## 3. Recorre el resto del panel (5 minutos)

1. Abre **Rosa María Treviño Garza**, un caso a medio camino con todas las piezas: pagos por solicitud al celular, QR, tarjeta y en mostrador, un familiar autorizando en su banco, una familiar sin parte asignada y el historial de movimientos.
2. En «En curso» también están un servicio recién abierto, un borrador y uno confirmado con montos personalizados y un pago de más. En las pestañas «Liquidados» y «Cancelados» hay dos liquidados y uno cancelado con saldo a devolver. Sus cobros están apagados porque los teléfonos son ficticios.
3. **Crea tu propio servicio** para probar el flujo completo de la funeraria:
   - Pulsa «Nuevo servicio», escribe cualquier nombre, deja «Sin paquete» y en «Conceptos adicionales» escribe `Prueba, 2`.
   - En «Quien coordina en la familia» pon tu nombre y tu celular. En «Familiares que van a cooperar» escribe `Otra persona, prima`.
   - Pulsa «Crear servicio y dividir el pago»: cada parte queda en $1.00.
   - En tu fila, «Cobrar con CoDi» te manda la solicitud a tu banco. Prueba también «Ajustar cuánto pone cada quien», «Excluir», «Registrar un pago en mostrador», «Enviar por WhatsApp» y «Cancelar servicio». Su página de familia te pedirá los últimos 4 dígitos de tu celular.
4. En **Conexión con pey** está lo que hace una funeraria real al conectarse: la API key, la dirección de su webhook con el último aviso recibido, «Generar QR de prueba» por un centavo y «Buscar pagos de los últimos 7 días», que concilia contra pey. En la cuenta demo las llaves están fijas.
5. La cuenta demo es compartida, así que **Ajustes** es de solo lectura y sus correos llegan a nuestro buzón.

## 4. Qué observar de la integración con pey

- **Solicitud CoDi al celular** (`POST /codi/pn`): es el canal principal. pey no avisa rechazos ni vencimientos, así que la solicitud vence en EntreTodos y se puede reenviar. Para no presionar a nadie en un momento así, el límite es de 3 envíos por persona en 24 horas, con 10 minutos de espera mientras la anterior siga vigente. Además, cada conexión puede mandar como máximo 10 solicitudes por hora.
- **QR de monto fijo** (`POST /codi/qr`) y **link de pago** (`POST /payment-link/create`) como alternativas. El servicio del jurado solo acepta CoDi.
- **Webhooks firmados**: cada funeraria tiene su propia URL. Se verifica la firma Standard Webhooks sobre el cuerpo crudo, se descartan duplicados por `webhook-id` y por `transactionId`, y el pago se asigna a su persona con la metadata que vuelve en `externalMetadata`. Un pago de más queda como excedente.
- **Si un webhook no llega**, las páginas consultan `GET /transaction/{id}`, `GET /transaction/codi/qr/{id}` y `GET /payment-link/{id}` al abrirse, y un cron diario concilia con `GET /transaction/api-key`. En el servicio, «Consultar pagos en pey» lo hace en el momento.
- **Correos** al equipo cuando el servicio se confirma y cuando se liquida.
- **Privacidad**: el concepto que ve el banco lleva el nombre de la funeraria y el folio, nunca el de la persona fallecida. Las páginas por enlace no se indexan, y quien coordina entra con los últimos 4 dígitos de su celular. El servicio del jurado no los pide.

## 5. Para revisar el código

- `pey/client.py`: cliente de la API. Las creaciones nunca se reintentan, para no cobrar dos veces.
- `pey/webhooks.py` y `funerals/views/integrations.py`: verificación y procesamiento de webhooks.
- `funerals/services.py`: asignación de pagos, estados y reglas de cobro.
- `funerals/tests/` y `pey/tests/`: 248 pruebas (`uv run pytest`).
- `README.md`, `SECURITY.md` y `CONTRIBUTING.md`: ambientes, seguridad y flujo de trabajo.

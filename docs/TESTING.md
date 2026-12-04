# Cómo probar EntreTodos

**Demo:** https://entretodos-psi.vercel.app
**Panel de la funeraria:** https://entretodos-psi.vercel.app/entrar/ con `demo@entretodos.mx` y la contraseña `[CONTRASEÑA DEMO]`.
**Código:** https://github.com/richigonzalez/entretodos (la cuenta del portal tiene acceso).

Todo corre en producción con la API real de pey. Los servicios de la funeraria demo son ficticios y tienen los cobros apagados, salvo uno: **el servicio del jurado, donde a cada familiar se le sugiere $1.00 y se cobra de verdad con CoDi.** Ese peso queda en la cuenta de la funeraria demo.

## 1. Abre el panel (1 minuto, en computadora)

1. Entra con la cuenta demo.
2. Abre el servicio de **Rosario Quintero Ávila**, el del jurado, y déjalo abierto: ahí verás llegar tu pago sin recargar.

## 2. Coopera con $1.00 como familiar (3 minutos, desde el celular)

1. Abre https://entretodos-psi.vercel.app/f/jurado/ . Es la página de quien coordina, Ofelia Ramos: doce veladoras y la barra de avance con la marca del anticipo.
2. Elige a alguien «Pendiente», de preferencia no el primero. Abre `https://entretodos-psi.vercel.app/a/jurado-N/`, donde N es su lugar en la lista, del 2 al 12. Verás «lo sugerido para ti es $1» con el monto ya escrito; se puede poner más o menos.
3. Paga de cualquiera de estas dos formas:
   - **Solicitud al celular:** escribe tu número y pulsa «Pagar desde mi app del banco». Autoriza la solicitud CoDi en la app de tu banco. Tu número no se guarda.
   - **Código QR:** abre el mismo enlace en la computadora, pulsa «Mostrar código QR» y escanéalo desde CoDi en la app de tu banco.
4. La página se actualiza sola: en segundos se enciende la veladora y aparece «Gracias». «Descargar comprobante» abre el PDF con la clave de rastreo.
5. El pago ya está en el panel y en `/f/jurado/`. Con $3.60, el anticipo de 30 %, el servicio queda confirmado; con $12.00, liquidado. Quince minutos después, los mismos enlaces abren una ronda nueva.

Si tu banco no tiene CoDi activado, actívalo en su app o paga con el QR.

## 3. Coopera sin ser de la familia (2 minutos, opcional)

En los velorios en México, amigos y conocidos suelen ofrecer ayuda. EntreTodos lo recibe de dos formas:

- **Enlace:** abre https://entretodos-psi.vercel.app/cooperar/jurado/ , escribe $1, tu nombre y unas palabras, y paga. Quien coordina ve tu nombre y tus palabras; nadie de fuera ve los montos de la familia.
- **Pantalla para la sala:** abre https://entretodos-psi.vercel.app/sala/jurado/ en una computadora y escanea el código desde CoDi. En un servicio real, cada quien escribe la cantidad en su banco; en el del jurado el QR es de $1.00.

Lo que llega de fuera baja lo sugerido a los familiares que todavía no cooperan.

## 4. Recorre el resto del panel (5 minutos)

1. Abre **Rosa María Garza de Treviño**, a medio cobrar: pagos por solicitud al celular, QR, tarjeta y en mostrador; un familiar autorizando en su banco; una familiar sin monto sugerido; cuatro cooperaciones de personas de fuera, dos con sus palabras y dos desde la sala.
2. También hay uno recién abierto, un borrador, uno con montos sugeridos a mano donde alguien puso de más, liquidados y uno cancelado con saldo a devolver. Verás también servicios de otros jurados.
3. **Crea tu propio servicio:**
   - Pulsa «Nuevo servicio», deja «Sin paquete» y en «Conceptos adicionales» escribe `Prueba, 2`.
   - Como quien coordina, pon tu nombre y tu celular. En «Familiares que van a cooperar» escribe `Otra persona, prima`. A cada quien se le sugiere $1.00.
   - En tu fila, «Cobrar con CoDi» te manda la solicitud. Prueba también «Ajustar lo sugerido a cada quien», «Excluir», «Registrar un pago en mostrador» y «Abrir pantalla para la sala». El «Enlace para la familia» pide los últimos 4 dígitos de tu celular.
   - Al terminar, pulsa «Cancelar servicio» para que nadie más pueda cobrarte desde la cuenta compartida.
4. En **Conexión con pey** está lo que hace una funeraria real al conectarse: la API key, su webhook con el último aviso recibido, un QR de prueba por un centavo y la búsqueda de pagos de los últimos 7 días. En la cuenta demo las llaves están fijas y **Ajustes** es de solo lectura.

## 5. Qué observar de la integración con pey

- **Solicitud CoDi al celular** (`POST /codi/pn`), el canal principal. pey no avisa rechazos ni vencimientos, así que EntreTodos vence la solicitud y permite reenviarla: hasta 3 por persona y, desde enlaces públicos, hasta 3 por celular al día.
- **QR de monto fijo** (`POST /codi/qr`) con la cantidad que cada quien elige, y **link de pago** (`POST /payment-link/create`) para tarjeta.
- **QR de monto abierto** (`POST /codi/qr` con `amount: 0`) en la pantalla de la sala. Vive pocas horas, nunca después de «Liquidar antes de»; cuando falta poco cambia por el enlace, que no deja pagar de más. Lo que rebasa el total queda marcado para devolver.
- **Webhooks firmados**, una URL por funeraria: firma Standard Webhooks sobre el cuerpo crudo, duplicados descartados por `webhook-id` y `transactionId`, y cada pago asignado a su persona con `externalMetadata`.
- **Si un webhook no llega**, las páginas consultan `GET /transaction/{id}`, `GET /transaction/codi/qr/{id}` y `GET /payment-link/{id}`, y un cron diario concilia con `GET /transaction/api-key`.
- **Privacidad**: el concepto que ve el banco lleva la funeraria y el folio, nunca el nombre de la persona fallecida. Las páginas por enlace no se indexan.

## 6. Para revisar el código

- `pey/client.py`: cliente de la API. Las creaciones nunca se reintentan, para no cobrar dos veces.
- `pey/webhooks.py` y `funerals/views/integrations.py`: verificación y procesamiento de webhooks.
- `funerals/domain.py` y `funerals/services.py`: lo sugerido, asignación de pagos y estados.
- `funerals/tests/` y `pey/tests/`: 292 pruebas (`uv run pytest`, con Postgres local).

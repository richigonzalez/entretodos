# Cómo probar EntreTodos

**Demo:** https://entretodos-psi.vercel.app
**Panel de la funeraria:** https://entretodos-psi.vercel.app/entrar/ con `demo@entretodos.mx` y la contraseña `[CONTRASEÑA DEMO]`.
**Código:** https://github.com/richigonzalez/entretodos (la cuenta del portal tiene acceso; `docs/TESTING.md` repite esta guía).

Todo corre en producción con la API real de pey. Los servicios de la funeraria demo son ficticios y no cobran. Cobran de verdad con CoDi el **servicio del jurado**, donde a cada familiar se le sugiere $1.00, y los que tú crees en el paso 4. Lo que pagues queda en la cuenta de la funeraria demo.

## 1. Abre el panel (1 minuto, en computadora)

1. Entra con la cuenta demo.
2. En «En curso», abre **Rosario Quintero Ávila**, el servicio del jurado, y déjalo abierto: ahí verás llegar tu pago sin recargar.

## 2. Coopera como familiar (3 minutos, desde el celular)

1. Abre la página de quien coordina, Ofelia Ramos, con doce veladoras y la marca del anticipo: https://entretodos-psi.vercel.app/f/jurado/
2. Elige a alguien «Pendiente» que no sea Ofelia y abre `https://entretodos-psi.vercel.app/a/jurado-N/`, donde N es su lugar en la lista (2 a 12). Verás «[Nombre], lo sugerido para ti es» con el monto ya escrito: $1, o menos si alguien de fuera ya cooperó en esta ronda. Puedes cambiarlo.
3. Paga de cualquiera de estas dos formas:
   - **Solicitud al celular:** escribe tu número y pulsa «Pagar desde mi app del banco». Autoriza la solicitud CoDi en la app de tu banco. Tu número no se guarda.
   - **Código QR:** abre el mismo enlace en la computadora, pulsa «Mostrar código QR» y escanéalo desde CoDi en la app de tu banco.
4. La página se actualiza sola: en segundos se enciende la veladora y aparece «Gracias». «Descargar comprobante» abre el PDF con la clave de rastreo.
5. El pago ya está en el panel y en `/f/jurado/`. Los pagos de todos los jurados se suman: con $3.60 (anticipo de 30 %) el servicio queda confirmado y con $12.00, liquidado. Quince minutos después de liquidarse, los mismos enlaces abren una ronda nueva.

Si la solicitud no te llega, tu banco no tiene CoDi activado para ese número: paga con el QR.

**Si te atoras:**
- «Abre la app de tu banco» sin que la pidieras: otro jurado le mandó una solicitud a esa persona. Pulsa «Pagar mejor con código QR» o elige a otra.
- «Ya enviamos 3 solicitudes a esta persona hoy»: elige a otra o paga con el QR.
- «Se enviaron muchas solicitudes desde esta conexión»: paga con el QR o usa los datos del celular.
- Todas las veladoras encendidas sin llegar a $12.00: abre cualquier enlace y usa «Cooperar con más».
- «El servicio ya está cubierto»: la ronda se completó; en máximo 15 minutos los mismos enlaces abren una nueva.

## 3. Coopera sin ser de la familia (2 minutos, opcional)

Amigos y conocidos pueden cooperar de dos formas:

- **Enlace:** abre https://entretodos-psi.vercel.app/cooperar/jurado/ y escribe $1, tu nombre y unas palabras. Luego pon tu celular y pulsa «Pagar desde mi app del banco», o pulsa «Prefiero pagar con QR». Quien coordina ve tu nombre y tus palabras; nadie de fuera ve los montos de la familia.
- **Pantalla para la sala:** abre https://entretodos-psi.vercel.app/sala/jurado/ en una computadora y escanea el código desde CoDi. En un servicio real cada quien escribe la cantidad en su banco; en el del jurado el QR es de $1.00.

Vuelve a `/f/jurado/`: lo sugerido a quienes todavía no cooperan bajó.

## 4. Recorre el resto del panel (3 minutos)

1. Abre **Rosa María Garza de Treviño**, confirmado y con 70 % cobrado: pagos por solicitud al celular, QR, tarjeta y uno registrado en mostrador; un familiar autorizando en su banco; una familiar sin monto sugerido; cuatro cooperaciones de personas de fuera, dos con sus palabras y dos desde la sala.
2. También hay uno recién abierto, un borrador, uno con montos sugeridos a mano donde alguien puso más, liquidados y uno cancelado con saldo a devolver.
3. **Crea tu propio servicio:**
   - Pulsa «Nuevo servicio», escribe cualquier nombre ficticio, deja «Sin paquete» y en «Conceptos adicionales» escribe `Prueba, 2`.
   - Como quien coordina, pon tu nombre y tu celular. En «Familiares que van a cooperar» escribe `Otra persona, prima` y pulsa «Crear servicio». A cada quien se le sugiere $1.00.
   - En tu fila, «Cobrar con CoDi» te manda la solicitud. Prueba también «Ajustar lo sugerido a cada quien», «Excluir», «Registrar un pago en mostrador» y «Abrir pantalla para la sala»: como faltan menos de $2,000, muestra un QR al enlace, no el de monto abierto. El «Enlace para la familia» pide los últimos 4 dígitos de tu celular.
   - Al terminar, pulsa «Cancelar servicio» para que nadie más pueda cobrarte desde la cuenta compartida.
4. **Conexión con pey**: API key, webhook con el último aviso, QR de prueba por un centavo y búsqueda de pagos. En la demo no se pueden cambiar ni las llaves ni **Ajustes**.

## 5. Qué observar de la integración con pey

- **Solicitud al celular** (`POST /codi/pn`): pey no avisa rechazos ni vencimientos, así que EntreTodos la da por vencida y permite reenviarla, hasta 3 veces por persona al día.
- **QR** (`POST /codi/qr`): de monto fijo por persona; en la pantalla de la sala, de monto abierto (`amount: 0`) mientras falten más de $2,000.
- **Link de pago** (`POST /payment-link/create`) para tarjeta.
- **Webhooks**: firma Standard Webhooks sobre el cuerpo crudo, duplicados descartados por `webhook-id` y `transactionId`, y `externalMetadata` liga cada pago a su persona.
- **Respaldo**: si un webhook no llega, cada página consulta a pey y un cron diario concilia.
- **Privacidad**: el banco ve la funeraria y el folio, nunca el nombre de la persona fallecida. Las páginas por enlace no se indexan.

## 6. Para revisar el código

- `pey/client.py` (las creaciones nunca se reintentan), `pey/webhooks.py`, `funerals/views/integrations.py`, `funerals/domain.py` y `funerals/services.py`.
- 296 pruebas en `funerals/tests/` y `pey/tests/` cubren 95 % del código de la app (`uv run pytest`, con Postgres local).

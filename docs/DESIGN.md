# EntreTodos: sistema visual "Veladoras"

## Idea
En un velorio mexicano cada quien enciende una veladora. En EntreTodos, cada familiar es una
veladora: cuando aporta, su veladora se enciende. El avance del pago se ve como una mesa de
veladoras que se van prendiendo, no como una barra genérica.

## Por qué no se parece a una página genérica
- Nada de fondo crema con serif y acento terracota: las páginas de la familia son de noche
  (morado luto saturado, no negro) y la única luz es la de las veladoras.
- No hay "kit de tarjetas SaaS": una hoja clara para pagar, listas con separadores y la mesa de
  veladoras. Radios distintos según jerarquía.
- Tipografía: Funnel Display (ligera para nombres, pesada para titulares y montos, cero sin
  barra) y Atkinson Hyperlegible Next para la interfaz, pensada para familiares mayores leyendo
  en el celular.
- Sin etiquetas en mayúsculas, sin "A · B · C", sin flechas en botones, sin monoespaciada.

## Paleta
| Token | Hex | Uso |
| --- | --- | --- |
| noche | #241929 | Fondo de las páginas de la familia y del encabezado del panel |
| luto | #5B3F7A | Acciones principales |
| cera | #F6EEE4 | Texto sobre noche, cera de las veladoras |
| flama | #F2A93B | Solo luz: flama, brillo y avance |
| salvia | #2F6B52 / #8CC4A6 | Pagado (claro / sobre noche) |
| cal | #F6F5F8 | Fondo del panel de la funeraria |

## Movimiento
- Un solo momento orquestado por página: las veladoras encendidas se prenden en secuencia al
  cargar; las nuevas (pagos que acaban de llegar) se encienden con una chispa.
- Flama: parpadeo lento y desfasado por veladora. Esperando autorización: brasa que pulsa.
- Portada: escena en bucle donde la familia va encendiendo veladoras, el total sube y el servicio
  pasa a "confirmado" al cruzar el anticipo.
- `prefers-reduced-motion`: todo queda en su estado final, sin animación.

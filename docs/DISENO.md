# Diseño de moooney

[English](DESIGN.md) · **Castellano**

Qué decide cada parte y por qué. Los diagramas están en [ARQUITECTURA.md](ARQUITECTURA.md) y el uso, en la [guía](GUIA.md).

## Principios

1. **Primero el cálculo, luego el modelo.** Leer extractos, evitar repetidos, sumar, prever y avisar es código normal y con
   pruebas. Un modelo solo interpreta nombres de comercio que nadie reconoce y redacta las respuestas de *Pregunta*.
2. **Una cifra, un valor.** El mismo dato sale igual en todas las páginas porque todas lo piden a la misma función. Los
   importes se redondean y se escriben en un solo sitio (`dinero.py`).
3. **Los datos no salen sin que lo decidas.** Ningún servidor viene configurado y las consultas a Internet están apagadas.
4. **Repetir no estropea.** Importar dos veces el mismo extracto no duplica nada.
5. **Lo que corriges manda.** Una corrección tuya vale para siempre y ningún modelo la cambia.
6. **Mejor callar que inventar.** Si faltan datos para una previsión o una nota, se dice y no se enseña un número.

## Importar

- Todo se lee por una sola puerta, `ingest/leer.py`. El Excel del Santander y del BBVA se reconoce por la cabecera, con los
  perfiles de `config/settings.yaml`. OFX, CAMT.053, MT940 y Norma 43 ya dicen qué es cada dato. Lo demás necesita un perfil aprendido.
- **Un banco nuevo se propone y lo confirma la persona.** `ingest/perfil.py` deduce columnas, fechas, decimales y signo mirando la
  columna entera, no celda a celda. Nada entra en la base antes de confirmarlo.
- **Cada idioma, en un solo sitio.** Los nombres de las columnas están en `ingest/columnas.py`; con ellos se elige también la codificación del
  fichero. Un banco nuevo se añade con un ejemplo inventado en `tests/test_catalogo_bancos.py`.
- **El saldo es la prueba.** El saldo de partida de cada movimiento tiene que ser el final de otro, en cualquier orden. Si
  el banco solo lo da al acabar el día, se suma lo que hay entre un saldo y el siguiente. Si falla más
  de la mitad, no se deja importar. Sin saldo no hay prueba, y la página lo dice y pide mirar lo que no esté claro.
- **Leer es estricto.** Una celda que no encaja en el perfil es un error con su fila, nunca una cifra aproximada. Lo pendiente o rechazado
  por el banco no se carga.
- **Cada fichero recuerda con qué perfil se leyó** (`import_profiles`): releerlo o repararlo da lo mismo aunque el del banco cambie.
- **Una moneda por base.** La fija el primer extracto (`meta.moneda`; sin ella, euros) y otra no entra: sumarla como si fuera la misma
  falsearía todas las cifras. No se convierte: se ofrece otra base para ella ([Varias monedas](#varias-monedas)). Un símbolo que usan varias monedas, como «$», se pregunta. Si el fichero mezcla monedas,
  se elige una y se dice cuántas filas quedan fuera. Los umbrales de los avisos están pensados en euros y se llevan a la escala de cada
  moneda (`monedas.py`). Los precios de los fondos se buscan en esa moneda.
- **Un país por base** (`meta.pais`, en `pais.py`): decide el IPC y las reglas de comercios. Las bases anteriores al ajuste no llevan la fila
  y son de España. En una nueva solo se deduce lo que es seguro: un euro o un dólar no dicen el país, así que se pregunta.
- El concepto se reescribe a una forma interna, con la operación delante, que es la del Santander (`ingest/banks.py` y
  `ingest/operaciones.py`). El resto de la app no distingue bancos. Con las transferencias importa además por privacidad: es lo que separa
  el nombre de la persona de la clave que puede ver un modelo.
- **Deshacer** quita los movimientos de una importación y su fichero, y relee los demás extractos por si alguno los compartía.
- El PDF del Santander («Extracto de cuentas personales») tiene su lector y se comprueba saldo a saldo. Si una sola fila no cuadra, no se importa nada.
- **Los demás PDF, sin plantillas por banco.** `ingest/letras_pdf.py` saca cada palabra con su sitio y `ingest/tabla_pdf.py` deduce la tabla: los
  nombres de columna de `columnas.py` y dónde caen fechas e importes. Salen filas como las de un Excel y sigue el mismo camino. Como una línea se
  puede perder sin que se note, el saldo es más exigente: un solo descuadre impide importar, y solo entra sin preguntar un formato ya
  confirmado, con su IBAN y con todos los movimientos comprobados. Lo que se queda fuera se cuenta en la página. Si no dice el
  año, se propone el más reciente y nada entra hasta que alguien lo confirma, fichero a fichero. Lo que se debe en una tarjeta cuadra igual con los
  signos cambiados: solo se da por comprobado si el documento pide un pago mínimo y se lee como tarjeta, o si no habla de tarjetas de crédito. Un tope de páginas, letras, palabras
  y tiempo evita que un PDF hecho a propósito cuelgue la aplicación.
- **Repetidos.** En una cuenta, un movimiento es su cuenta, fecha, importe y saldo posterior. El concepto no cuenta, porque el
  banco lo escribe distinto según el informe. La fecha admite unos días de diferencia si importe y saldo coinciden. En una
  tarjeta no hay saldo: cuentan cuenta, fecha e importe. También cuando la misma cuenta llega por un formato con saldo y otro sin él. Las claves iguales se cuentan: si el fichero trae tres y la base
  tiene dos, entra una.
- Se avisa de los solapes sospechosos y de los huecos, que es cuando el saldo de una fila no enlaza con la siguiente.
- Borrar un movimiento lo aparta en `transactions_removed`, para poder deshacerlo y para que no vuelva a entrar.

## Categorías

Cada comercio se decide una vez, no cada movimiento. `categorize/normalize.py` convierte el concepto del banco en una clave
estable: quita terminal, ciudad, referencias y tarjeta. Los nombres de persona se cambian por un código de cuatro letras,
un HMAC con una sal que solo existe en tu equipo: cada destinatario conserva su clave sin que se lea quién es.

La clave baja por esta cascada y se queda donde encaja: tu corrección, tus reglas, las reglas generales, el parecido con otra
clave ya conocida (si hay modelo de embeddings) y, por último, el modelo. Con poca confianza o «Otros», pasa a la cola de
revisión. La lista de categorías es cerrada (`config/categories.yaml`) y sus descripciones son lo que se le explica al modelo.

**Reglas por país.** España usa solo `config/rules.yaml` (y `bizum.yaml`, que vale para todos), sin el paquete común: así ninguna categoría cambia para quien ya estaba. Los demás
cargan `categorize/paises/comun.yaml` (marcas internacionales y operaciones del banco) y el de su país, si lo hay. Un paquete solo lleva marcas
que no admiten duda: una palabra corriente o un nombre que vende de todo se deja sin regla, porque un hueco se revisa y un error no se ve.

Los nombres se guardan en mayúsculas y sin tildes, como los escribe el banco. Las tildes y las mayúsculas correctas se ponen
al enseñarlos (`nombres.py`, `taxonomy.py`), así que no afectan a las comparaciones.

### Bizum: lo que dice la nota

Casi todo Bizum recibido devuelve un gasto compartido. Contarlo como ingreso inflaba a la vez lo que entra y lo que se gasta en cenas o gasolina.

- **El tema entra en la clave, la nota no.** `normalize.py` busca en la nota palabras enteras de una lista cerrada y añade el tema: `BIZUM RECIBIDO RESTAURANTES`.
  Del texto libre y del nombre no queda nada en la clave, así que tampoco llega a un modelo.
- **Ante la duda, sin tema.** Se quedan fuera las palabras con varios sentidos («casa», «gas», «coche»), las notas con dos temas y las que pueden ser un
  ingreso o algo compartido («clases de pádel»). La cena de un viaje es del viaje.
- **Lo compartido es `expense` con importe positivo**, como la devolución de una tienda: resta de su categoría y el ahorro no cambia. Transferencias
  puede salir en negativo. La previsión no repite la devolución de una tienda, pero sí los Bizum, si son lo normal de los últimos meses (la mediana).
- **Las reglas están en `categorize/bizum.yaml`**, dentro del paquete, y no en `config/rules.yaml`: quien tiene su copia no las habría recibido. Mandan
  antes las reglas propias.
- **Al actualizar**, los que ganan tema se vuelven a decidir aunque la clave vieja estuviera corregida a mano: entonces no se podían distinguir. Los que
  siguen sin tema conservan esa corrección.

**Un solo movimiento.** Un Bizum o una transferencia no dicen siempre lo mismo, así que la categoría de un movimiento puede ir aparte de la de su
comercio. Se guarda en `overrides` por su huella, y la pone la base con disparadores, como el flujo: vale tras reimportar, recalcular claves o
recategorizar sin que cada sentencia tenga que acordarse. «Con la misma nota» la da también a los Bizum que lleguen.

### Tipo de flujo

Cada movimiento lleva un `flow_type`, que decide cómo cuenta:

| Tipo | Ejemplo | Cómo cuenta |
|---|---|---|
| `expense` | supermercado, recibo de la luz | Gasto. Las devoluciones restan |
| `income` | nómina | Ingreso |
| `transfer_internal` | traspaso entre cuentas propias | No cuenta |
| `investment` | aportación a un fondo | Ahorro, no gasto |
| `card_settlement` | cobro mensual de la tarjeta | Gasto, salvo si has importado las compras de esa tarjeta |

Mientras un movimiento no tiene categoría, cuenta por su signo: `income` si entra en una cuenta, `expense` si sale o si es de una
tarjeta. Lo pone la propia base (disparadores de `db/schema.sql`), entre por donde entre.

Después, `repo.flujos_sin_categoria` aparta lo que los demás movimientos dejan claro que no es gasto ni ingreso: el mismo importe que sale de
una cuenta y entra en otra en tres días (traspaso) y lo que entra en una tarjeta sin ser de un comercio donde has comprado (su pago). «DEVOLUCION X»
resta del gasto si hay compras en X.

## Cálculos

- **Mes en curso y meses completos.** Las medias y comparaciones usan solo meses completos. Lo que es de hoy (saldo, previsión)
  no se mezcla con un mes pasado. Las funciones reciben la fecha (`as_of`), de modo que un día pasado se puede reproducir.
- **Recurrentes.** Un comercio lo es si sus cargos siguen un periodo reconocible. El importe puede variar. De ahí salen el
  calendario, los gastos fijos y los avisos de subida.
- **Fin de mes.** Lo ya gastado y cobrado, más los recurrentes que faltan, más el gasto variable normal de los días que quedan.
- **Meses siguientes.** Tres métodos sencillos compiten prediciendo meses ya conocidos y gana el que menos se equivoca. El
  rango sale de esos errores y promete acertar 8 de cada 10 veces; una prueba lo comprueba con series inventadas.
- **Presupuestos.** La propuesta es la mediana de los últimos meses completos, con un recorte en lo variable.
- **Avisos.** Cada uno es una regla que se puede explicar en una frase. Llevan una clave para no repetirse.
- **Metas.** Parten del mes medio reciente y separan lo fijo de lo variable, para no contar dos veces el mismo recorte.
- **Textos.** Las frases con cifras del Resumen, Tendencias y el Informe las escribe la app. Un modelo puede equivocarse al
  copiar un número o al sacar una conclusión, y aquí no compensa.

### Solvencia estimada

Es una nota propia de 0 a 100 sobre hábitos, no la de un banco. Pesa la tasa de ahorro (25), el colchón en meses de gasto (25),
la estabilidad de los ingresos (20), los meses sin números rojos (20) y la carga de gastos fijos (10). La deuda solo entra
si declaras que todas tus deudas se pagan desde cuentas importadas: sin eso, la nota premiaría no haber enseñado un préstamo.

Un colchón de menos de un mes o un descubierto reciente ponen un tope a la nota, porque un buen ahorro no los compensa. Los
umbrales son referencias internas y están juntos en `analytics/score.py`. Sin tres meses completos no hay nota.

### Inversiones

El extracto dice cuánto aportas, no lo que vale. Las participaciones se estiman dividiendo cada aportación entre el precio de
su día, y puedes corregir el valor con el que da tu banco. El listón es el IPC: cada aportación, actualizada desde su
mes. Así, aportar más no parece rentabilidad.

El IPC es el del país de la base y solo se usa si sus precios van en la moneda de las cuentas. Al actualizar se cambia la serie entera, porque
las oficinas cambian de base y mezclar dos daría una inflación falsa. Si falta un mes en medio (Estados Unidos no publicó octubre de 2025), la
subida entre sus vecinos se reparte por igual y la página lo dice. Eurostat se lee de `prc_hicp_minr`: `prc_hicp_midx` acaba en diciembre
de 2025.

## Modelos

La app habla con cualquier servidor compatible con la API de OpenAI y no trae ninguno puesto. Todo pasa por `llm/client.py`,
que reintenta, registra cada llamada en `llm_calls` y se adapta a los servidores que rechazan `max_tokens`,
`response_format` o `temperature`.

Al clasificar en tanda, un modelo que falla varias veces seguidas deja de recibir preguntas (`LLMClient.racha`): una basta si no acepta la clave o
si, en el propio equipo, agota la espera; tres, si el servidor no atiende; ocho, si lo que contesta no vale. Lo clasificado se guarda y el motivo sale en pantalla.
Lo que dice el servidor al rechazar una petición va solo al registro del programa, sin nada que se parezca a lo enviado ni a la clave.

Hay cuatro papeles (`redaccion`, `embeddings`, `sugerencias` y `clef`) y solo el primero hace falta. Se eligen en *Ajustes* o en
`config/llm.yaml`. Si cambias la dirección a otro servidor, la clave guardada se borra: así no se le manda a quien no es suya.

**Qué recibe un modelo.** Para categorizar: la clave limpia, el tipo de operación, el importe medio redondeado y cada cuánto
aparece. Para los posibles repetidos: además, el importe exacto y los días de separación. En *Pregunta*: tu pregunta y totales
por mes, categoría o comercio. `llm/anonymize.py` corta cualquier texto con forma de IBAN, tarjeta o referencia larga.

**Qué no ve.** El concepto original, tu cuenta, los nombres de persona reconocidos y tu saldo. En *Pregunta*, el saldo, el
valor de las inversiones y las proyecciones viajan como un hueco (`{{nombre}}`) que la app rellena al enseñar la
respuesta (`llm/ocultos.py`).

**Modelos de decisión.** Con un modelo de chat, `ChatJsonDecider` pide JSON con esquema. Un modelo tipo
[Clef-Flash](https://huggingface.co/Cloudflare/clef-flash) no conversa: recibe un único mensaje de usuario con este JSON
como texto y responde con otro.

```json
{"state": "Clave: LIBRERIA INVENTADA. Tipo: compra con tarjeta. Importe medio: 20 EUR. Apariciones: 3.",
 "questions": {"category": {"type": "choice", "criteria": {"Compras": "ropa, libros, tecnología", "Otros": "no se sabe"}}}}
```

```json
{"answers": {"category": {"choice": "Compras", "confidence": 0.91}}}
```

`moooney eval-modelo` mide el acierto del que uses contra comercios etiquetados a mano.

## Consultas a Internet

Son opcionales y quedan en `web_calls`. Para un comercio dudoso se busca solo su nombre limpio (OpenStreetMap, un SearXNG tuyo,
DuckDuckGo o Google Places) y el resultado sirve para volver a preguntar al modelo. Para las inversiones se consulta el precio
de los fondos que confirmas y el IPC del país (INE, Eurostat, ONS o BLS), del que solo sale su código. Nunca salen importes ni fechas de movimientos.

## Web

- FastAPI, Jinja y HTMX, sin paso de compilación. Las librerías y las fuentes se sirven desde el repositorio.
- **Memoria de cálculos** (`db/memoria.py`). Mientras la base no cambia, la misma pregunta da la misma respuesta y no se
  repite la cuenta. Caduca al cambiar la base, también desde otro proceso, el día o los ajustes que entran en las cuentas.
- Los ficheros estáticos llevan `?v=` con su contenido, así que el navegador los guarda sin quedarse nunca con uno viejo.
- **Una base, varios procesos.** SQLite en modo WAL y un cerrojo de fichero: la web y la vigilancia no importan a la vez.
- **Seguridad.** Escucha en `127.0.0.1`. Sin usuario ni contraseña solo responde por IP o `localhost`. Rechaza formularios de
  otro origen, y la política de contenido impide cargar o enviar nada fuera. Lo que escribe un modelo se enseña como texto.

### Actualizar

- **La base lleva su versión** (`PRAGMA user_version`, `ESQUEMA` en `db/repo.py`). Si es anterior, se copia y después se cambia; si no se puede copiar, no
  se abre. Si es posterior, tampoco: el programa viejo no sabe qué hay dentro. Lo mismo antes de recalcular los nombres de los comercios.
- **Cada versión publicada deja una base inventada** en `tests/bases/`, con las cifras que daba. `test_actualizar.py` las abre todas y exige las mismas
  cifras, al céntimo, y las mismas filas.

### Primer arranque

- **Una pantalla, sin pasos**: idioma, primer extracto y dónde quedan los datos. La demo es un enlace. Si se llega desde otro equipo y no hay contraseña, se
  dice cómo ponerla; se mira la dirección pedida, porque dentro de un contenedor la web siempre escucha en todas.
- **El idioma del navegador** solo se propone en una instalación sin estrenar y sin idioma elegido. Se guarda al hacer algo en ella. Quien ya la usaba, o ha
  borrado sus datos para empezar de cero, no nota nada.

### Varias monedas

- **Otra base, no otra columna** (`espacios.py`). Con la moneda como dato en cada fila, una consulta que olvidase filtrarla sumaría dos. En ficheros
  distintos no puede pasar, y ninguna consulta cambia. La base de siempre no se mueve.
- **La moneda va en cada petición**, no en el servidor: dos pestañas pueden ver dos. La página dice de cuál es (`X-Moneda`), y la cookie solo decide
  al entrar. Si se pide una que no está, sale un 404, nunca otra. La memoria de cálculos ya iba por fichero.
- **Se abre a mano y con un extracto delante.** El fichero espera sin cargarse hasta que se confirma. Desde entonces cada base lleva la suya apuntada
  (`meta.moneda_fija`): vaciarla o restaurar una copia no se la cambia, y la copia de otra moneda se rechaza.
- **Sin moneda escrita y con varias abiertas**, se pregunta, salvo que la cuenta ya se conozca.
- **Un trabajo cada vez y un solo cerrojo** para todas. Un trabajo lleva apuntadas sus cuentas desde que empieza, así que cambiar de moneda no lo desvía, y
  su registro solo se ve en ellas.
- **Los comercios corregidos no se comparten.** Un comercio puede repetirse en dos monedas, pero copiarlo exigiría sincronizar bases. Las reglas, que
  son ficheros, sí valen en todas.

### Idioma

- **Uno por instalación**: vale igual para la página, los trabajos y los avisos que se guardan, sin pasar el idioma de función en función.
- **El castellano es la clave.** Una frase sin traducir sale en castellano, nunca un código. Con el castellano puesto no se carga nada más.
- **Las categorías no cambian en la base**: son datos, y las reglas y los presupuestos las nombran.
- **El catálogo se lee del `.po`**, sin compilarlo antes: un paso menos para quien traduzca.

## Fuera, a propósito

- **Conexión directa al banco.** Exige ser o contratar un agregador regulado y que un tercero vea los movimientos.
- **Varios usuarios y sincronización.** Es una app para una persona y un equipo.
- **Modelos estadísticos complejos.** Con dos o tres años de datos mensuales aprenderían ruido y no se podrían explicar.

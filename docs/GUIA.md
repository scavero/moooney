# Guía de uso

[English](GUIDE.md) · **Castellano**

Lo que hace falta para usar moooney con tus datos. Para probarlo con datos inventados basta con el [README](../README.es.md).

[Con tus datos](#con-tus-datos) | [Modelos](#modelos) | [Las páginas](#las-páginas) | [Privacidad](#privacidad) | [Docker](#docker) | [Actualizar](#actualizar) |
[Automatizar](#automatizar-en-windows) | [Conexiones](#automatización-y-conexiones-opcionales) | [CLI](#cli) | [Configuración](#configuración)

## Con tus datos

1. **Exporta** los movimientos de tu cuenta desde la web del banco. Luego súbelos en la página
   *Importar* (arrastrar o elegir) o déjalos en `data/excel/`:
   - **Santander**: Cuentas → Movimientos → filtro de fechas amplio → Descargar → Excel.
   - **Santander, fechas antiguas**: el PDF «Extracto de cuentas personales», con texto que se pueda seleccionar. Se comprueba
     saldo a saldo: si algo no cuadra, no se importa nada.
   - **BBVA**: Cuentas → Movimientos → Exportar → Excel («Últimos movimientos»).
   - **Tarjeta de crédito del Santander**: sus movimientos en Excel, en cualquiera de sus dos formatos
     (`.xlsx` con «Divisa» o `.xls` con «Importe EUR»). La de débito no hace falta: ya viene en la cuenta.
     Las compras cuentan una a una y la liquidación mensual de la cuenta deja de contar
     como gasto en los meses que cubre, así que nada se cuenta dos veces.

   - **Cualquier otro banco**: Excel, CSV, Norma 43 (`.n43`, `.q43`, `.aeb`), OFX, QIF, MT940 (`.sta`, `.940`) o CAMT.053 (`.xml`), una cuenta por fichero. Si puedes elegir, mejor uno que
     traiga el saldo de cada movimiento: con él se comprueba que todo está bien leído. La primera vez se abre
     *¿Lo leo bien?*, con los movimientos ya interpretados. Compáralos con los de tu banco, cambia lo que no cuadre e
     impórtalos. El siguiente extracto de ese banco ya se reconoce.
   - **PDF de cualquier banco**, si el texto se puede seleccionar. Úsalo cuando no haya Excel ni CSV: un PDF no tiene columnas de verdad y
     moooney las deduce. La primera vez se revisa como los demás; después entra solo si pone el IBAN y los saldos cuadran hasta el último céntimo.
     Si no cuadran, no se puede importar; si no trae saldos, te lo dice y lo miras tú. Si el PDF no dice de qué
     año es, te lo pregunta. No lee PDF escaneados, con contraseña ni con varias cuentas.
   - **Moneda**: la pone tu primer extracto. Si el banco solo escribe «$», moooney te pregunta cuál es. Si subes uno en otra
     moneda, te ofrece llevarla aparte: ver [Varias monedas](#varias-monedas).
   - **Si te equivocas**, *Deshacer* en el historial de *Importar* quita ese extracto entero.

   Se detecta el banco por la cabecera del fichero; puedes mezclar bancos en la misma carpeta. Los
   extractos pueden solaparse: un movimiento ya cargado no vuelve a entrar. Importar avisa
   si hay repetidos o si los saldos no encajan.
2. **Modelos (opcional)**: apunta moooney a tu servidor de modelos como se explica en
   [Modelos](#modelos). Sin modelos también funciona: categoriza por reglas y memoria, y el informe sale de
   los cálculos deterministas.
3. **Reglas propias (opcional)**: copia `config/rules.local.example.yaml` a `config/rules.local.yaml` y añade
   los comercios de tu zona o los servicios que pagas. Ese fichero no entra en git y manda sobre las reglas
   generales.
4. **Arranca** la web y sube tu primer extracto:

```powershell
uv run moooney web
```

   La primera vez, la pantalla *Empieza con un extracto* solo pide eso, en el idioma de tu navegador (o deja mirar antes una demo).
   Al subirlo se importa, se categoriza y se recalculan recurrentes y avisos. Lo que quede dudoso se revisa en *Comercios*; el resto
   de botones está en *Importar → Avanzado*.

5. **Cada mes**: exporta el mes nuevo y súbelo en *Importar*: se importa y categoriza al momento. También
   puedes dejarlo en `data/excel/` y pulsar *Importar*. Nada se duplica. Si prefieres
   olvidarte, `uv run moooney watch` vigila la carpeta y corre la pipeline sola (o una tarea programada, más abajo).

## Modelos

Son opcionales. Sirven para poner categoría a los comercios que moooney no conoce y para usar *Pregunta*. Vale cualquier
servidor compatible con la API de OpenAI, y no viene ninguno puesto.

1. Instala [Ollama](https://ollama.com) y descarga un modelo según la memoria de tu gráfica, o la unificada de un Mac:

   | Memoria | Modelo | Ocupa |
   |---|---|---|
   | 8 GB | `ollama pull qwen3.5:4b` | 3,3 GB |
   | 12 GB | `ollama pull qwen3.5:9b` | 6,6 GB |
   | 24 GB | `ollama pull qwen3.5:27b` | 17 GB |

2. En los ajustes de Ollama, sube **Context length** a 16k (o arráncalo con `OLLAMA_CONTEXT_LENGTH=16384`). Con menos de 24 GB
   trae [4k](https://docs.ollama.com/context-length), y a *Pregunta* no le llega.
3. En *Ajustes* de moooney, pulsa **Probar conexión** con la dirección vacía: busca Ollama o LM Studio en tu equipo y enseña los
   modelos que tienes. Elige uno, prueba otra vez y guarda.

La prueba no solo mira si conecta: le pide al modelo una consulta inventada y dice si sirve para *Pregunta*. Vale cualquier otro
que sepa usar herramientas («tools») y ocupe como mucho unas tres cuartas partes de la memoria. Los de la tabla están elegidos
por tamaño y por eso; no hemos medido cuál acierta más. Para medir el tuyo con tus comercios, `moooney eval-modelo`.

| Servidor | Dirección |
|---|---|
| [Ollama](https://ollama.com), en tu equipo | `http://localhost:11434/v1` |
| Ollama, con moooney en Docker | `http://host.docker.internal:11434/v1` |
| [LM Studio](https://lmstudio.ai), en tu equipo | `http://localhost:1234/v1` |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`), en tu equipo | `http://localhost:8080/v1` |
| Un servicio de pago | La que indique, casi siempre acabada en `/v1` |

**Quién recibe qué.** Con un modelo en tu equipo no sale nada. Con un servicio de terceros, ese servicio recibe lo que se
explica en [Privacidad](#privacidad).

En «Más modelos» puedes añadir otros tres, todos opcionales:

| Modelo | Para qué | Si falta |
|---|---|---|
| Parecidos (embeddings) | Reconocer variantes del nombre de un comercio | Se pregunta al principal |
| Sugerencias | Terminar tus frases en *Pregunta*. Mejor uno pequeño y rápido | Salen sugerencias fijas |
| Decisión | Elegir la categoría con un modelo tipo [Clef-Flash](https://huggingface.co/Cloudflare/clef-flash). Uno de chat no vale aquí: *Probar conexión* lo comprueba | Lo hace el principal |

**Sin la web.** Lo mismo se puede poner con variables de entorno, en `data/.env` o en un `.env` copiado de
[`.env.example`](../.env.example). Manda el entorno, después `data/.env` (donde guarda *Ajustes*), después `.env` y por
último `config/llm.yaml`. Las variables se llaman `LITELLM_*` por compatibilidad y valen para cualquier servidor.

A los modelos de Ollama que razonan antes de responder, moooney les pide que no lo hagan. En otro servidor, si deja respuestas en
blanco, mira `chat_extra` en `config/llm.yaml`. Al clasificar, cada respuesta tiene un tope de 4.000 tokens: da para un razonamiento corto,
y uno que no acaba nunca se corta y se dice.

Si el servidor está en tu equipo, moooney pregunta de una en una y espera hasta 5 minutos cada respuesta, para dar tiempo a cargar
el modelo. Si está fuera, hace hasta 8 preguntas a la vez y espera 30 segundos. Para cambiarlo, pon `timeout_s` y `max_concurrency` en
`config/llm.yaml`: lo que escribas manda. En una copia de la 2.8.0 o anterior ya venían escritos un 30 y un 8, y se toman como no elegidos;
si los quieres de verdad, borra la línea `backoff_s`.

## Las páginas

La web tiene cinco secciones y «Datos» aparte; las páginas que comparten sección son pestañas dentro de ella:
**Resumen** (y Avisos, con los recurrentes), **Movimientos**, **Tendencias**, **Plan** (presupuestos y metas, en una
misma página), **Pregunta** (e Informe mensual) y **Datos** (Importar, Comercios y Ajustes). Las categorías se guardan
sin tilde y se enseñan con ella.

- **Resumen**: abre con una cifra y un **veredicto en una frase**, calculados sin modelo. Con el mes en
  curso la cifra es la previsión a fin de mes («Vas camino de ahorrar 396 € este mes»); con el mes
  cerrado, el ahorro. Debajo, **tu saldo** (sumando todas las cuentas) día a día y su previsión a 30 días, con
  los cobros y recibos que faltan y el punto más bajo; ingresos, gastos y apartado; y el **flujo del dinero**,
  que une de dónde viene con en qué se va. Al elegir una categoría, las gráficas de la página se quedan con ella.
  Después, una sola lista **«Para mirar»**: avisos sin ver, comercios por revisar y hallazgos serios
  (colchón corto, meses en rojo, una categoría que ya supera un mes normal). Y, plegado, el ritmo del mes.
  Si más de una cuarta parte del dinero del periodo no tiene categoría, lo avisa bajo la cifra:
  mientras, cuenta por su signo, y un Bizum o un traspaso recibido puede inflar el ahorro.
- **Tendencias**: previsión a fin de mes, colchón en meses y qué está cambiando en cada categoría (tendencia,
  cambios de escalón, meses raros y cuánto es gasto de fondo), con sus dos últimos años dibujados, su previsión y su
  rango. También la solvencia estimada, dónde se ha ido el dinero y la tabla mes a mes.
- **Inversiones** (dentro de Tendencias): lo que valen tus fondos y planes frente al IPC de tu país, mes a mes, y el ahorro
  aparte (otra cuenta o efectivo, que no se revaloriza), con su proyección a interés compuesto (rentabilidad supuesta por ti).
- **Trimestre, año o rango** (selector de periodo del Resumen): los totales del periodo frente al anterior
  equivalente (cortado a la misma altura si está en curso): ingresos, gastos, ahorro, cada categoría con su
  diferencia, el gasto mes a mes y el mes más caro y el más barato.
- **Movimientos**: filtros por periodo (mes, trimestre, año o un rango de fechas), categoría, flujo, cuenta y texto, totales del filtro; la
  categoría se corrige en la propia fila, para todo el comercio. Para cambiar **solo un movimiento**, ábrelo con «···» y elige en «Solo este»; en un
  Bizum puedes marcar que valga para todos los de su misma nota. **Exportar CSV** descarga el filtro completo listo
  para Excel. Con varios bancos, el saldo del resumen es la suma del último saldo de cada cuenta.
- **Los Bizum** van por lo que pone la nota. Si te devuelven una «cena», resta de Restaurantes; si pagas la «gasolina», suma en Transporte; si te
  pagan unas «clases», es un ingreso. Sin una nota clara, lo recibido se toma como la devolución de un gasto compartido y resta del gasto, en
  Transferencias. El ahorro del mes es el mismo de las dos formas. Si casi todos los que recibes son ingresos, ponle Ingresos a «Bizum recibido» en
  *Comercios*.
- **Comercios**: la **cola de revisión** es la página. Cada clave dudosa o sin categoría (las que importan primero: dos o más
  movimientos o 30 € o más; dentro de ellas, de más a menos dinero) aparece como titular con su evidencia (los últimos movimientos, la categoría actual
  con su confianza y lo que dice la web), tres sugerencias con tecla (1-3), Enter para confirmar y S para
  saltar. Una corrección se aplica a todos los movimientos del comercio para siempre. **Sin modelo**, así se
  le pone categoría a todo; mientras tanto, lo que sale cuenta como gasto y lo que entra como ingreso. La tabla completa de
  claves, con fuente, confianza y filtros, queda plegada debajo. Antes de revisar a mano, *Importar → Avanzado* ofrece
  **Reintentar dudosos** (se vuelve a preguntar al modelo con el tipo de operación y el resumen web) y
  **Segunda opinión** (el modelo de texto revisa por lotes y solo sustituye si está seguro). En **Tus reglas**
  creas una regla sin tocar YAML («empieza por» / «contiene» → categoría), con vista previa de a qué afecta.
- **Recurrentes**: abre con **lo que te ha subido** (cuotas que cambian de precio y recibos al alza, con su
  coste al año) y sigue con el calendario de cargos de los próximos 30 días.
- **Plan · presupuestos** (propuesta con la mediana de 6 meses, ajuste en línea, seguimiento con proyección).
- **Plan · metas** (en la misma página, plegado hasta que se usa): cuánto quieres juntar y para cuándo, cuándo llegas a tu ritmo y un simulador «qué pasaría si»
  que recorta categorías o da de baja recurrentes.
- **Avisos** (presupuesto al 80 / 100 %, importe anómalo, cargo duplicado, recurrente nuevo, subida de
  precio, recibo al alza, ingreso que no llega, saldo proyectado negativo, comisiones).
- **Informe mensual**: cómo ha ido el mes, dónde se va el dinero y qué recortar, por impacto. Lo escribe la app, sin
  ningún modelo, y siempre con los datos del momento.
- **Pregunta**: un asistente al que preguntas por tus gastos o pides consejo. Las cifras salen de
  consultas deterministas sobre tus totales (nunca movimientos sueltos) y el modelo de texto las
  redacta; cada respuesta dice qué ha consultado.
- **Importar**: arrastrar el Excel y nada más: se importa, se categoriza y se recalculan las alertas solo.
  La página avisa únicamente de lo que pide acción (extractos sin importar, movimientos sin categoría, comercios
  dudosos) y guarda el resto de botones tras «Avanzado» (recategorizar, consultas en Internet, copias,
  borrado). Historial de importaciones y trabajos.
- **Ajustes**: el servidor de modelos (y la clave de Google Places, opcional) sin tocar ficheros, con prueba de
  conexión, el interruptor de modo offline y la auditoría de lo que ha salido a modelos e Internet. Las claves nunca se muestran enteras.
  También el idioma, el país y el límite de la tarjeta.

## Idioma

En *Ajustes*, «Idioma»: castellano o inglés. Una instalación nueva empieza en el de tu navegador, si es uno de los dos. Cambian las páginas, las cifras, las fechas y los nombres de
las categorías, y *Pregunta* responde en ese idioma. Las categorías que añadas tú se ven como las escribas. En los ficheros que descargas
(CSV, QIF) las categorías van siempre en castellano, para que otros programas las reconozcan aunque cambies de idioma. Vale para toda la instalación; también se puede fijar con
`MOOONEY_IDIOMA=en`. La línea de órdenes va en el mismo idioma; los nombres de las órdenes y de las opciones no cambian.

## País

En *Ajustes*, «País»: decide con qué inflación se comparan tus inversiones y qué comercios se reconocen sin modelo. Quien ya usaba
moooney sigue en España. En una instalación nueva lo pone tu primer extracto si no deja dudas (es del Santander, del BBVA o Norma 43, o su
moneda es de un solo país); si las deja, te lo pregunta. Al cambiarlo se repasan las categorías que no has puesto tú.

- **Inflación**: España (INE), los demás países de la UE, Islandia, Noruega y Suiza (Eurostat), Reino Unido (ONS) y Estados Unidos
  (BLS, los últimos 20 años). Si tus cuentas van en otra moneda que la del país, no se compara, y la página lo dice.
- **Comercios**: hay reglas para España, Reino Unido, Irlanda, Francia, Alemania, Italia, Portugal y Estados Unidos. En los demás solo se
  reconocen las marcas internacionales; el resto lo decides tú o el modelo.
- **Precios de los fondos**: se buscan en la moneda de tus cuentas. Los de Estados Unidos no suelen encontrarse: pon tú el valor.

## Varias monedas

Cada moneda tiene sus propias cuentas: nunca se suman ni se convierten. Al subir en *Importar* un extracto en otra, moooney te lo dice y
espera a que pulses «Abrir cuentas en…». Desde entonces hay un selector pequeño en el menú, y toda la app enseña solo la elegida. Los
siguientes extractos van solos a la suya. Con una sola moneda no verás nada de esto.

- **Va por moneda**: extractos, movimientos, categorías que corriges, presupuestos, metas, inversiones, avisos, conversaciones, deuda declarada,
  país, inflación, formatos de banco que enseñas y copias. Deshacer, borrar los datos y restaurar solo tocan la que estás viendo.
- **Es común**: contraseña, idioma, modelos y reglas de comercios, también las tuyas.
- **Dónde están**: las primeras siguen en `data/moooney.db`; las demás, en `data/monedas/USD/`, con su base, `excel/`, `backups/` y `budgets.yaml`.
  Para llevártelo todo, copia la carpeta `data` entera, no solo la primera base.
- **Vigilancia**: `moooney watch` mira la carpeta de cada moneda. Un extracto de otra ya abierta que dejes en `data/excel/` se pasa a la suya. Si no
  está abierta, no se importa y lo dice.
- **Terminal**: `moooney --moneda USD status`, y así con cualquier orden. Sin `--moneda`, las primeras.
- **Fuera de la web**: `/api/summary?moneda=USD`. Sin ella, las primeras. Con varias, la respuesta trae `moneda`.

## Privacidad

- `data/`, `reports/`, `config/budgets.yaml` y `.env` están ignorados por git y fuera de la imagen Docker.
  La clave guardada desde *Ajustes* vive en `data/.env`, con permisos solo del usuario en Linux.
- A los modelos van claves de comercio limpias (sin IBAN, saldos ni referencias) con su importe
  medio redondeado, los cargos que puedan estar repetidos y, en *Pregunta*, lo que escribes y totales. Una barrera (`llm/anonymize.py`) rechaza cualquier texto con forma de IBAN, tarjeta o
  referencia larga antes de enviarlo. El saldo de las cuentas y del ahorro aparte, lo que valen y han ganado tus
  inversiones y las proyecciones que salen de ahí los pone la app en la respuesta de Pregunta: el modelo solo ve un hueco.
  Lo que aportas cada mes a inversión, y si vas ganando o perdiendo, sí le llega. Todo queda en `llm_calls` y `web_calls`, a la vista en *Ajustes*.
- En recibos, transferencias y Bizum, todo nombre que no parezca una empresa va al modelo como «NOMBRE OCULTO ABCD», y la app lo vuelve a poner en la
  respuesta. Si tu banco no dice qué operación es, solo se tapan los que llevan un nombre de pila conocido.
- Para comparar tus inversiones con el IPC se consultan Financial Times, quefondos.com y la oficina de estadística que toque (INE,
  Eurostat, ONS o BLS): solo salen el nombre del fondo o su código, cuando tú pulsas «Buscar» o lo has confirmado, y tu país. Nunca importes ni fechas.
- Lo que escribe un modelo se enseña sin enlaces, imágenes ni HTML, y el navegador solo deja que las páginas carguen
  y envíen datos a tu moooney.
- La web solo escucha en `127.0.0.1` por defecto. Si la expones en tu red (`--host 0.0.0.0`, Docker, un proxy),
  pon `MOOONEY_USER` y `MOOONEY_PASSWORD` en el entorno o en `data/.env` y reinicia: toda la web pedirá usuario
  y contraseña (sesión de 30 días; cambiar la contraseña o el segundo factor las cierra todas). Sin esas dos variables no pide nada. Si el acceso queda a medias (solo una de las dos, por
  ejemplo), moooney no arranca y dice qué falta. `moooney web --host 0.0.0.0` sin contraseña tampoco, salvo que añadas `--sin-clave`.
  `/health` responde sin sesión, para vigilar que está viva. Es un único usuario, no un sistema de cuentas;
  si un agente o un script tiene que entrar, dale su propia cuenta con `MOOONEY_AGENT_USER` y `MOOONEY_AGENT_PASSWORD`
  (puede hacer lo mismo que tú; se retira quitando esas dos variables y reiniciando).
  Sin usuario y contraseña la web solo responde por IP o `localhost`; para entrar por un nombre de dominio
  añádelo a `MOOONEY_ALLOWED_HOSTS` (separados por comas) o, mejor, pon usuario y contraseña.
  Tras 5 intentos fallidos en 15 minutos desde una IP (en IPv6, desde la misma red) hay que esperar. Con un proxy delante, pon su dirección en
  `MOOONEY_TRUSTED_PROXIES`: sin ella, moooney ve a todos con la del proxy, y los fallos de uno hacen esperar a los demás. No hace falta si el proxy está en el
  mismo equipo, fuera de Docker. «Salir» cierra esa sesión, también si alguien copió la cookie. Para cerrar todas, borra la
  línea `MOOONEY_SESSION_SECRET` de `data/.env` y reinicia.
- `MOOONEY_OFFLINE=1` (o `true`) bloquea toda llamada a modelos y a Internet, también los avisos al móvil.
- Las librerías y las fuentes de la web (htmx, Chart.js, Fraunces, Work Sans y los símbolos de DejaVu Sans) se sirven desde el propio repo:
  la web no hace ninguna petición externa.

## Docker

### Con la imagen publicada

La del [README](../README.es.md#empezar): guardas [compose.yml](compose.yml) y ejecutas `docker compose up -d`, sin clonar ni
construir nada. Después abre http://127.0.0.1:8765 y sube tus extractos en *Importar*. Tus datos, ajustes e informes no están
en una carpeta tuya sino en un volumen de Docker (`datos`): `docker compose down` lo conserva y `docker compose down -v` lo
borra. Las variables como `MOOONEY_USER` van en ese fichero, bajo `environment:`. No vigila ninguna carpeta en busca de
extractos nuevos.

### Desde un clon

En la carpeta del repositorio:

```powershell
docker compose up -d
```

La primera vez construye la imagen. Después abre http://127.0.0.1:8765 y configura los modelos en *Ajustes*, o
copia `.env.example` a `.env` antes de arrancar. `./data`, `./config` y `./reports` se montan como volúmenes:
la imagen no contiene datos. moooney corre con el uid 1000, así que en esas tres carpetas tiene que poder escribir. En Linux, si
`id -u` dice otro número, lo sencillo es la imagen publicada. Para que la pipeline corra sola cuando dejes un Excel nuevo en `data/excel/`:

```powershell
docker compose --profile watch up -d
```

El puerto solo se publica en `127.0.0.1`. Si la sirves a otros equipos, pon antes usuario y contraseña
([Privacidad](#privacidad)): sin ellos, cualquiera que llegue a la web ve tus movimientos.

**En un servidor doméstico.** Hay una ficha para [CasaOS y ZimaOS](catalogos/casaos.yml) (*App Store → Custom install → Import*) y otra
para [Unraid](catalogos/unraid.xml) (cópiala en `/boot/config/plugins/dockerMan/templates-user/`), y un YAML para
[TrueNAS](catalogos/truenas.yml) (*Apps → Discover Apps → ⋮ → Install via YAML*). Las tres piden contraseña, porque
ahí la página se ve desde toda la red. Usan la imagen publicada. No están en sus tiendas ni probadas en esos
sistemas: solo con Docker y sus mismas opciones.

## Actualizar

Desde un clon, `git pull` (y `docker compose up -d --build` si usas Docker). Con uv sin clonar, la orden de siempre,
`uvx --managed-python --from https://github.com/scavero/moooney/archive/refs/heads/main.zip moooney web`, mira cada vez
si hay versión nueva y la baja sola. Sin Internet esa orden falla: con `uvx --offline --managed-python --from …` (el
resto igual) arranca la última que bajaste. Con la imagen publicada ([compose.yml](compose.yml)), `docker compose pull`
y `docker compose up -d`. Tu base se pone al día sola al arrancar. Antes de cambiarle nada se guarda una copia en
`data/backups/`, y el sitio exacto sale en el registro y en *Importar → Avanzado → Copias de seguridad*. Para volver a
ella, `moooney backup --restore <fichero>`. Una base que ya haya abierto una versión más nueva no se abre con una
anterior: lo dice y no toca nada (desde la primera versión posterior a la 2.7.0; las de antes no lo miran).

## Automatizar en Windows

En lugar de dejar `watch` corriendo, una tarea programada que ejecute `moooney watch --once` cada día a las 9
importa lo que haya nuevo en `data/excel/`, categoriza, enriquece (si está activado) y recalcula alertas.
Desde PowerShell, en la carpeta del repo:

```powershell
$uv = (Get-Command uv).Source
schtasks /Create /TN "moooney" /SC DAILY /ST 09:00 /F /TR "`"$uv`" run --directory `"$PWD`" moooney watch --once"
```

`schtasks /Run /TN moooney` la lanza a mano y `schtasks /Delete /TN moooney /F` la quita. En Linux o macOS,
la misma línea en `cron`: `0 9 * * * cd /ruta/moooney && uv run moooney watch --once`.

## Automatización y conexiones (opcionales)

Todo viene apagado. Se activa con variables en el entorno o en `data/.env` y reiniciando la web y la vigilancia.

| Variable | Qué hace |
|---|---|
| `MOOONEY_NTFY_URL` | Avisos al móvil con [ntfy](https://ntfy.sh) (`https://ntfy.tu-dominio/tema`) o Gotify (`https://gotify…/message?token=…`): avisos nuevos, fallos de la vigilancia o de la copia, recordatorio de exportar. Solo textos genéricos, sin cifras ni comercios. Título «Equipo · Finanzas: qué pasa» con prioridad y etiqueta `finanzas` de ntfy. |
| `MOOONEY_EQUIPO` | Nombre del equipo en el título de los avisos (por defecto `moooney`). |
| `MOOONEY_REMIND_DAYS` | Días sin datos nuevos antes de recordarte que exportes el extracto (35). También sale en el Resumen. |
| `MOOONEY_AUTO_RETRY=1` | Una vez al día, la vigilancia vuelve a categorizar los comercios pendientes. |
| `MOOONEY_OFFSITE_DIR` + `MOOONEY_BACKUP_KEY` | La copia diaria se guarda también cifrada (AES, clave derivada de tu frase) en esa carpeta: un disco USB o una carpeta de red montada. Se comprueba descifrándola. Para volver: `moooney backup --decrypt fichero.enc` y después `--restore`. |
| `MOOONEY_TOTP_SECRET` | Segundo factor en la entrada. Genera el secreto con `moooney totp-secret` y añádelo a Aegis o Google Authenticator. |
| `MOOONEY_AUTH_HEADER` + `MOOONEY_TRUSTED_PROXIES` | Inicio de sesión delegado en Authelia o Authentik: la web acepta el usuario de esa cabecera (p. ej. `Remote-User`) solo si la petición viene de esas IP o redes (la del proxy). Con `MOOONEY_USER` puesto entra únicamente ese usuario; sin él, cualquiera que el proxy deje pasar. |
| `MOOONEY_TRUSTED_PROXIES` | Dirección o red del proxy, separadas por comas. También sola: es de quien se cree la IP del visitante (`X-Forwarded-For`) al contar los intentos fallidos. |
| `MOOONEY_API_TOKEN` | `GET /api/summary` con `Authorization: Bearer …` da los totales del mes (sin movimientos, comercios ni saldo), para Home Assistant u otro panel. |

Sensor de Home Assistant (`configuration.yaml`):

```yaml
rest:
  - resource: https://moooney.tu-dominio/api/summary
    headers: {Authorization: !secret moooney_token}
    scan_interval: 3600
    sensor:
      - {name: "Gasto del mes", value_template: "{{ value_json.gastos }}", unit_of_measurement: "€"}
      - {name: "Avisos de moooney", value_template: "{{ value_json.avisos_pendientes }}"}
```

**En el móvil:** abre la web en Chrome o Edge y elige «Instalar» o «Añadir a pantalla de inicio». En Android, desde la
app del banco, «Compartir» el extracto con moooney lo sube y lo importa, en cualquiera de los formatos que lee
Importar. Es cosa de Android: Safari en iPhone no deja que una web reciba ficheros.

**Carpeta sincronizada:** la vigilancia importa todo lo que aparece en `data/excel`. Si la sincronizas con
Syncthing (o la compartes por SMB) con la carpeta de descargas del portátil o del móvil, basta con exportar el
extracto: en unos minutos está importado. Con Docker desde un clon, monta esa carpeta sincronizada en `./data/excel`.

**Actual Budget y Firefly III:** en Movimientos, «QIF» y «OFX» exportan el filtro actual para Actual (el OFX lleva
un identificador por movimiento: reimportarlo no duplica). Para Firefly III, exporta el CSV y carga en su Data
Importer la configuración de `/transactions/firefly-importer.json`, que asigna cada columna.

**Calendario:** en Avisos, «Calendario (.ics)» descarga los cargos e ingresos previstos de los próximos tres meses.

## CLI

Todo lo de la web, desde la terminal. `uv run moooney --help` lista los comandos. Con [varias monedas](#varias-monedas), `--moneda USD` delante del comando:

| Comando | Qué hace |
|---|---|
| `inspect FICHERO` | Comprueba que se entiende un extracto (solo estructura, nunca valores) |
| `ingest` | Importa los extractos nuevos de `data/excel/` (repetirlo no duplica) |
| `status [--json]` | Estado de la base; opción JSON para scripts |
| `merchants` | Claves de comercio con transacciones e importe |
| `categorize` | Cascada de categorización; `--refresh-rules`, `--rebuild-keys`, `--enrich`, `--retry-dudosas`, `--second-opinion`, `--no-llm`, `--dry-run` |
| `enrich` | Enriquecimiento externo; `--dry-run --out fichero` lista las consultas sin enviar nada |
| `review` | Corregir a mano dudosas y Otros |
| `eval-modelo` | Mide al modelo contra claves etiquetadas a mano |
| `metrics`, `recurring`, `budget init\|set\|show`, `alerts` | Analítica |
| `report` | Informe mensual con consejos; lo guarda también en `reports/` |
| `ask` | Pregunta al asistente (`moooney ask "¿cómo voy este mes?"`); `--new` empieza conversación |
| `watch` | Vigila `data/excel/` y corre la pipeline; `--once` para tareas programadas. Guarda una copia de la base al día y conserva las 14 últimas |
| `backup` | Copia de la base ahora (esta no se borra sola); `--list` las enseña y `--restore <fichero>` vuelve a una, si está sana y es de moooney |
| `export` | Movimientos categorizados a CSV; `--month`, `--category`, `--out` |
| `web` | Interfaz web local |
| `reset` | Empezar de cero: borra movimientos, importaciones y extractos; sin `--yes` solo cuenta |
| `dedupe` | Movimientos repetidos entre extractos solapados; los quita con `--apply` |
| `totp-secret` | Genera el secreto del segundo factor |
| `demo` | Base sintética para probar sin datos reales |
| `snapshot` | La web pública de GitHub Pages: la página de presentación y la demo en solo lectura. Solo desde el repositorio clonado |
| `moooney --version` | Muestra la versión instalada |

Con `uv run moooney status --json` se escribe un solo objeto JSON con claves sin traducir:
`transactions`, `uncategorized` e `imports` (enteros), `date_min`, `date_max` y `last_import_at`
(fechas o instante de la última importación, como texto ISO, o `null` si no hay datos).
Son los agregados de la moneda elegida, igual que en la tabla, sin movimientos individuales, identificadores de cuentas, conceptos ni importes.

## Configuración

Desde un clon, también con Docker, `config/`, `data/` y `reports/` son las de la carpeta del repositorio. Con la imagen
publicada de Docker, las tres están dentro del volumen `datos`. Si moooney está instalado como paquete
(uvx, pipx), las tres están en tu carpeta de usuario; `moooney web` dice cuál al arrancar:

| Sistema | Carpeta |
|---|---|
| Windows | `%LOCALAPPDATA%\moooney` |
| macOS | `~/Library/Application Support/moooney` |
| Linux | `~/.local/share/moooney` (o `$XDG_DATA_HOME/moooney`) |

Para elegir otra, `MOOONEY_HOME`. Ahí, una versión nueva pone al día los ficheros de `config/` que no hayas cambiado; los que sí, no los toca.
Para pasar de un clon al paquete, copia dentro tus carpetas `data`, `config` y `reports`.

| Fichero | Para qué |
|---|---|
| `config/settings.yaml` | Rutas, perfil del Santander y perfiles de otros bancos (`banks:`), alias de columnas |
| `config/categories.yaml` | Taxonomía cerrada; las descripciones son lo que se le explica al modelo |
| `config/rules.yaml` | Reglas regex → categoría para España, la primera que casa gana. Las de otros países y las de los Bizum van dentro del programa (`src/moooney/categorize/paises/` y `bizum.yaml`) |
| `config/rules.local.yaml` | Reglas propias (comercios de tu zona, servicios que usas); ignorado por git y con prioridad sobre las demás, en cualquier país |
| `config/llm.yaml` | Servidor y modelos por defecto (vacío). Lo que pongas en *Ajustes* manda |
| `config/enrichment.yaml` | Enriquecimiento: disparador, vetos, proveedores, tope de consultas. Viene apagado; el interruptor de la web guarda tu elección en `enrichment.local.yaml` (fuera de git). Solo se buscan compras con tarjeta |
| `config/budgets.yaml` | Tus límites mensuales (ignorado por git; `budget init` lo crea). Los de otra moneda, en su carpeta |
| `data/.env` | Lo guardado desde *Ajustes*, claves incluidas (ignorado; manda sobre `./.env`, no sobre el entorno) |

Otro banco no necesita configuración: se le enseña a moooney en *Importar* y lo aprendido queda en la base
(*Importar → Avanzado → Bancos aprendidos*, de donde también se copia para compartirlo). Los perfiles de `settings.yaml`, bajo `banks:`, son
para Excel que haya que reconocer siempre sin preguntar. Si su concepto no lleva el tipo de operación delante como el del Santander, llevan un constructor de concepto en
`ingest/banks.py` que lo reescriba a esa forma (el del BBVA es el ejemplo).

# Cambios

## Sin publicar

- Instalar ya no pide git: los README lo explican paso a paso, con `uvx` y el ZIP del código.
- Con esa orden las versiones nuevas llegan solas; sin Internet hay que añadir `--offline`.
- En Windows, con la base puesta como enlace simbólico, la web podía enseñar cifras viejas: ahora se abre el fichero de verdad.
- «Compartir con moooney» desde el móvil admite todos los formatos de extracto, no solo Excel y PDF. Gracias a
  [Saksham576](https://github.com/Saksham576) (#38).
- `moooney --version` dice qué versión tienes instalada. Gracias a Imraan (#42).

## 2.10.3 · 2026-12-31

**Las primeras contribuciones de fuera**, las dos de [GodBoii](https://github.com/GodBoii). ¡Gracias!

- `moooney inspect` explica qué ha entendido de un CSV de un banco que no conoce: qué es cada columna, el orden de las fechas y el
  separador decimal. No enseña nada de lo que pone el extracto (#31).
- `moooney status --json` da el estado de la base para usarlo desde otros programas: solo recuentos y fechas (#33).

**Instalar a la primera.**

- `uvx` arranca también si git no crea enlaces simbólicos, lo habitual en Git para Windows: la configuración que lleva el paquete
  ya son ficheros, no enlaces.
- Los README dicen lo que faltaba: ten uv al día, en un Mac con Intel usa Docker, en Windows PowerShell es `curl.exe` y la
  descarga con Docker son unos 90 MB.
- La guía separa el Docker de la imagen publicada del de un clon, y avisa de los permisos (uid 1000).
- `reports/` ya viene en el repositorio, así que Docker no la crea como root al usar el compose de un clon.

**Pruebas.** Una daba por hecho que el año es 2026 y habría fallado desde el 1 de enero. La encontró
[Saksham576](https://github.com/Saksham576) (#26).

## 2.10.2 · 2026-12-31

Versión de seguridad: conviene actualizar, sobre todo si entras desde otros equipos o usas un modelo que no está en el tuyo.

**Antes de actualizar, mira si te toca:**

- Si tienes un proxy delante, pon su dirección en `MOOONEY_TRUSTED_PROXIES`. Sin ella todo funciona, pero cinco contraseñas mal puestas por
  uno hacen esperar a todos.
- moooney ya no arranca con el acceso a medias (usuario sin contraseña, por ejemplo): dice qué falta. Tampoco con `--host 0.0.0.0` y sin contraseña,
  salvo que añadas `--sin-clave`. En Docker sí arranca, y lo avisa en todas las páginas.
- Con Authelia o Authentik y `MOOONEY_USER` puesto, solo entra ese usuario.

**Qué se ha corregido:**

- **Nombres de personas**: en recibos, transferencias y Bizum, el modelo recibe «NOMBRE OCULTO» en lugar de cualquier nombre que no parezca una empresa. Tú
  sigues viendo el nombre. Puede que algún comercio poco claro lo tengas que categorizar tú.
- **Pregunta** ya no puede sacar un movimiento suelto pidiendo un solo día: el mínimo es una semana, y los comercios, desde 28 días.
- **Entrar y salir**: «Salir» anula también una copia de la sesión, y poner el segundo factor cierra las que había. Un código no vale dos veces, y probar códigos
  desde muchas direcciones ya no se salta la espera.
- **Ficheros**: un Excel o un concepto preparados para ello ya no pueden parar moooney, ni desde la carpeta vigilada.
- **Copias y disco**: la copia cifrada no pasa en claro por la carpeta de destino, restaurar una ajena no trae sus automatismos, y la base y las copias solo las lee
  tu usuario.
- `MOOONEY_OFFLINE` funciona también con `true` o `yes`, y corta los avisos al móvil.
- Más formatos de IBAN, teléfono y documentos de otros países no salen hacia el modelo.
- La página de moooney y la demo están ahora en [moooney.app](https://moooney.app/). Las direcciones antiguas llevan a la nueva.

## 2.10.1 · 2026-12-31

- En los meses antiguos, la línea de la media ya no se sale de la gráfica del Resumen.

## 2.10.0 · 2026-12-31

- **La línea de órdenes, también en inglés**: la ayuda y lo que escribe cada orden van en el idioma de *Ajustes* (o `MOOONEY_IDIOMA=en`). Los nombres de
  órdenes y opciones no cambian, y `moooney budget set` entiende también «Food».
- Un YAML para instalarlo en TrueNAS, aún sin probar allí.

## 2.9.0 · 2026-12-31

- **Importa PDF de cualquier banco**, si el texto se puede seleccionar. Comprueba los saldos al céntimo: si no cuadran, no deja importar; si no los hay,
  te pide que lo mires. Si el PDF no dice de qué año es, te lo pregunta antes de guardar nada. No lee PDF escaneados ni con contraseña.
- **Con un modelo en tu equipo** (Ollama, LM Studio), moooney pregunta de una en una y espera a que cargue. Si el modelo falla varias veces seguidas, para,
  dice por qué y luego sigue por donde iba.
- El Resumen avisa si más de una cuarta parte del dinero no tiene categoría, y *Probar conexión* comprueba también el modelo de decisión.
- Las guías explican cómo instalar con la imagen ya publicada, sin descargar el código.

## 2.8.0 · 2026-12-30

**Seguridad: conviene actualizar.** Con las versiones anteriores, abrir un enlace a *Movimientos* o *Comercios* preparado por otra persona podía ejecutar
código en la página. Y con `MOOONEY_AUTH_HEADER`, otro programa del mismo equipo podía entrar sin contraseña.

- Además: un fichero malicioso ya no cuelga la web ni llena la memoria o el disco; otra web no puede deshacer tus correcciones; al cambiar de servidor de
  modelos no se le manda la clave del anterior; y DuckDuckGo es solo DuckDuckGo, sin preguntar también a otros buscadores.
- **Los Bizum van por lo que dice su nota.** Lo que te devuelven de una cena resta de *Restaurantes* en vez de contar como ingreso. Los que ponía la app se
  vuelven a decidir; los que corregiste tú se quedan, salvo los que ahora tienen tema. Y se puede cambiar la categoría de un solo movimiento.
- **Varias monedas**, cada una con sus cuentas y sin mezclarlas ni convertirlas.
- **Tu país**, en *Ajustes*: la inflación de 32 países y las reglas de comercios de siete, además de España.
- **También en inglés**: categorías, demo, nombres que pone la app, avisos al móvil, guía, arquitectura y diseño.
- *Ajustes* propone un modelo según la memoria de tu gráfica, busca Ollama y comprueba que el elegido sirve.
- Sin datos, la app empieza por pedir el primer extracto, en el idioma de tu navegador, y enseña cada concepto como lo escribe el banco.
- Antes de actualizar tu base se guarda una copia, y una base más nueva que el programa no se abre.
- El Resumen ya no falla si se abre con un extracto recién cargado y aún sin categorizar.
- Instalación como paquete, sin pandas ni numpy, y una imagen de Docker de 284 MB en vez de 715. Fichas para CasaOS y Unraid, aún sin probar allí.
- [Página de presentación](https://scavero.github.io/moooney/) en inglés y castellano. La demo pasa a `/demo/`; los enlaces antiguos llevan a su sitio nuevo.
- Portada y clips nuevos en el README, y la previsión del saldo, [medida](docs/RELIABILITY.md).

## 2.7.0 · 2026-12-30

- **Todas las páginas, en inglés**: también Plan, Tendencias, Inversiones, Avisos, Pregunta, Comercios y el informe del mes, con sus frases y sus
  gráficas. Los nombres de las categorías y la demo siguen en castellano por ahora.
- *Pregunta* responde en el idioma de la página. Sus cifras se comprueban contra tus datos igual que antes, estén escritas «1.235 €» o «€1,235».
- En castellano, los porcentajes de mil o más llevan su punto: «+1.100 %».

## 2.6.0 · 2026-12-30

- **En inglés: Resumen, Movimientos, Importar y Ajustes.** Se elige en *Ajustes* («Idioma»). El resto de páginas y los nombres de las categorías
  siguen en castellano por ahora.
- Los importes, los porcentajes y las fechas se escriben como toca en cada idioma: «1.235 €» y «6 oct», o «€1,235» y «Oct 6».
- Sin datos y en la demo, un botón cambia de idioma sin tener que encontrar *Ajustes*.
- Un idioma nuevo es un fichero de traducción, sin tocar código (*Idiomas*, en ARQUITECTURA.md). Una prueba avisa si algo se queda sin traducir.

## 2.5.0 · 2026-12-30

- **Sin categoría también cuenta.** Un movimiento sin categoría suma como gasto o ingreso por su signo hasta que la tenga. Antes no sumaba, y sin
  un modelo configurado el Resumen decía que habías gastado 0.
- No cuentan dos veces, aunque no tengan categoría: un traspaso entre dos cuentas tuyas, el pago de la tarjeta y su cobro en el banco. Lo devuelto
  por un comercio resta del gasto.
- *Comercios* enseña también los que no tienen categoría, empezando por los que más dinero mueven, para ponérsela a mano sin modelo.
- El primer extracto ya se categoriza solo; antes había que pulsar un botón.
- «Pago con tarjeta en X» y «Compra tarj. 1234 X» se reconocen como X. Antes todas esas compras quedaban en un mismo comercio, «Con».
- Las devoluciones en inglés, francés, alemán e italiano van con su comercio.
- Con más de una cuarta parte del dinero sin categoría no hay nota de solvencia: se dice qué falta.
- *Plan* avisa cuando no puede proponer límites, en vez de volver a la misma página.

## 2.4.0 · 2026-12-30

- **Cuentas en 67 monedas, no solo en euros.** La fija tu primer extracto, y toda la app pasa a usarla: símbolo, decimales y a partir
  de qué importe se avisa. Un extracto en otra se rechaza en vez de sumarse mal.
- Si el banco solo escribe «$», «kr» o «¥», se pregunta qué moneda es. Si el fichero trae varias, eliges cuál se carga y se dice cuántas filas
  quedan fuera.
- En una cuenta con compras en el extranjero cuenta el importe cargado, no el de la compra.
- El IPC y el precio de los fondos son de la zona euro: con otra moneda no se muestran.
- Todavía no entran las monedas de tres decimales, como el dinar kuwaití.
- Al enseñarle un banco nuevo, la vista previa se actualiza en cuanto cambias una columna; antes hacía falta escribir primero el nombre de la
  cuenta.
- El panel lateral se puede reducir a iconos, con el botón junto al logo. Se recuerda en ese navegador.

## 2.3.0 · 2026-12-30

El lector, medido con 145 extractos públicos que no había visto: a la primera leía bien 114. Con estos arreglos, 140.

- **Norma 43** (`.n43`, `.q43`, `.c43`, `.aeb`, `.csb`), el formato común de los bancos españoles, con varias cuentas por fichero. Se comprueba el
  número de movimientos y el saldo final; si no cuadra o está cortado, no entra.
- El saldo se encuentra aunque la columna tenga un nombre desconocido, siempre que encaje con todos los movimientos. Así se comprueban más bancos.
- Ficheros sin cabecera: se distinguen el importe del saldo y los cargos de los abonos.
- Una portada separada de otra manera que la tabla ya no impide leerla.
- Nombres de columna de Ucrania, Nationwide y ZKB, y los escritos con guiones bajos.
- Un MT942, que no es un extracto, dice lo que es y qué pedirle al banco.

## 2.2.0 · 2026-12-30

El lector de extractos, contrastado con muestras públicas de decenas de bancos.

- **MT940** (`.sta`, `.940`, `.txt`), el formato de muchos bancos de Alemania, Países Bajos y Polonia. Se comprueba con sus saldos.
- Nombres de columna en más de veinte idiomas, y ficheros con letras checas, polacas, búlgaras, griegas o bálticas.
- Si el signo va en otra columna (debe/haber, D/C, Af/Bij…), se encuentra aunque no tenga un nombre conocido.
- El saldo también sirve de prueba cuando el banco solo lo da al acabar el día.
- El concepto partido en dos líneas se lee entero, y ya no se confunde con un IBAN o una referencia.
- Las filas de saldo inicial, saldo final y totales no entran como movimientos.
- Una comisión que el banco ya ha descontado del importe no se resta dos veces.
- Si un fichero no vale, se dice por qué: cuenta de inversión, aviso de abonos (CAMT.054) u otra moneda.

## 2.1.0 · 2026-12-30

- **Extractos de cualquier banco de la zona euro.** Excel, CSV, OFX, QIF y CAMT.053. La primera vez que ve uno, moooney enseña cómo lo
  ha entendido; el siguiente ya lo reconoce. Nada se guarda antes de confirmarlo.
- Si el extracto trae saldo, se comprueba con él que columnas, signos y decimales están bien, y no deja importar uno mal leído.
- **Deshacer una importación** desde el historial, con copia de la base antes. Lo que también venga en otro extracto se conserva.
- La misma cuenta por un formato con saldo y por otro sin él ya no entra dos veces.
- Un Excel con los títulos del Santander pero sin IBAN se enseña antes de importarlo: puede ser de otro banco.
- Lo aprendido de un banco se puede copiar para compartirlo, sin movimientos ni cuenta.
- Los extractos en otra moneda se rechazan con un aviso.
- Logo e icono nuevos: la tercera «o» de moooney, en color.
- La primera visita ya no puede tumbar la app: con varias páginas pedidas a la vez, la demo se crea una sola vez.

## 2.0.0 · 2026-12-30

Primera versión pensada para que la use cualquiera.

- **Tú eliges el servidor de modelos, desde *Ajustes*.** Vale cualquiera compatible con la API de OpenAI, en tu equipo o
  de un servicio, con clave o sin ella. No viene ninguno puesto y sin él funciona todo lo demás.
- Basta un modelo. Los de parecidos, sugerencias y decisión son opcionales.
- Al cambiar a otro servidor se borra la clave del anterior, para no enviársela a quien no es suya.
- La vigilancia de la carpeta usa lo que cambies en *Ajustes* sin reiniciarla.
- `eval-clef` pasa a llamarse `eval-modelo`. En `config/llm.yaml` ya no hace falta `decider`: categoriza `clef` si lo hay y,
  si no, `redaccion`.

# Cambios

## Sin publicar

- **Inversiones frente al IPC** (Tendencias → Inversiones): enseña los movimientos marcados como inversión, busca
  por su nombre qué fondo es cada uno y lo propone para confirmarlo; si no acierta, se le da el ISIN o el código DGS
  del plan. Con lo confirmado estima lo que vale y lo compara, mes a mes y acumulado, con lo que tendría que valer
  para no perder contra el IPC del INE. La vigilancia actualiza precios e IPC una vez al día.
  La rentabilidad no depende de cuándo se aporta (con un solo fondo es la de sus precios) y en el móvil las tablas
  caben sin deslizar.
- **Gráficas**: se repintan cuando termina de cargar la tipografía; en la primera visita salían cortadas las cifras del eje.
- **Iconos**: los símbolos de la interfaz (actualizar, tema, plegables, «tu media»…) van en una fuente propia; en equipos sin
  fuente de símbolos salían como cuadrados. `app.css?v=88`.
- **Demo pública**: ya no pide `/sw.js` ni el manifiesto de instalación, que allí daban 404; la app los conserva.
- **Solvencia estimada: la deuda puntúa si declaras que se ve entera**: con `MOOONEY_DEBTS_COMPLETE=1` entra un
  sexto factor (20 %) con las cuotas de préstamo sobre los ingresos y, si pones `MOOONEY_CARD_LIMIT`, el uso
  medio del límite según las liquidaciones de la tarjeta. Las dos se ponen en Ajustes. Sin la variable, la nota no cambia.
- **Revisión general del repo (seguridad, fiabilidad, analítica y web)**:
  - **Seguridad y recursos**: `_same_origin` rechaza `Origin: null` (iframes sandboxed); `/login` y
    `auth.valid_token` ya no fallan con 500 si `proxy_auth` está activo sin usuario/contraseña local;
    `save_upload` valida la salud zip (`_xlsx_sano`) también cuando un `.xlsx` llega renombrado a
    `.xls`; `envfile.MANAGED` incluye `MOOONEY_EQUIPO` para `data/.env` y `./.env`; `LLMClient`
    protege su `httpx.Client` con un cerrojo, implementa `with LLMClient(...)`, convierte respuestas
    HTTP 200 no JSON en `LLMError` registrando el fallo, y `service.py` cierra siempre el cliente.
  - **Analítica y chat**: `gasto_en_comercio` incluye el mes en curso y acota `meses` (1–60);
    `gasto_por_categoria` termina `ultimos_12_meses` en el mes pedido; `insights.py` codifica con
    `quote` los enlaces de categorías y comercios (`&`, `+`, espacios); en `trends.py` se elimina
    `_suavizado` sin uso, `_suavizado_n` suaviza solo desde el escalón y `_backtest` no filtra un
    escalón futuro a prefijos anteriores.
  - **Web, HTMX y CSS**: `transactions` genera todos sus enlaces con un único ayudante `tx_url`
    (sin concatenar `category=` ni mantener `group=cat` en «Ver los N →»), y el formulario de filtros
    conserva `group=cat`; el delta mensual de Ingresos en el Resumen pinta `pos` al subir; el acordeón
    de Tendencias (`summary.js`) se reengancha en `htmx:afterSettle`/`htmx:historyRestore`, ignora
    toggles anidados y respeta `location.hash`, mientras `trends.html` y el teclado de `merchants.html`
    evitan listeners duplicados tras `hx-boost` (y `Ctrl+S` ya no salta la cola); `.job .bar` deja de
    pisar la marca `.today` de las barras de presupuesto; `cat_options.html` añade la opción
    «Sin categoría…» cuando falta categoría; `avisos.html` enlaza «Ver comercio →» en `bill_rising`;
    `chat_turn.html` añade etiqueta para `ahorro`; `merchants.html` y `period.html` actualizan textos
    desfasados. `app.css?v=87`, `solvency.css?v=4`, `summary.js?v=13`.

- **Movimientos: un color por categoría y agrupación por categoría**: cada movimiento lleva un punto
  del color de su categoría (17 colores nuevos `--cat-1..17`, uno por categoría del taxonomy, 4,9:1
  sobre el papel claro y 6:1 sobre el oscuro —son marcas, no texto—). Y la lista se puede agrupar
  «Por día» (la de siempre, paginada) o «Por categoría»: cabeceras con el color de la categoría, su
  importe total del conjunto filtrado y un enlace «Ver los N →» al filtro de esa categoría, con un
  avance de 12 movimientos por grupo. `app.css?v=86`.
- **El texto del veredicto se queda al lado de las cifras a anchuras intermedias**: a contenidos
  estrechos (ventana ~1000-1400 px, con la barra lateral) el texto saltaba a la línea siguiente
  dejando media fila vacía. Ahora tiene `flex: 1 1 280px` (se envuelve dentro de su columna mientras
  queden 280 px de fila) y una franja 1001-1279 px con tipografía reducida (cifra 64 px, texto 18 px)
  para mantenerse al lado; solo cae debajo cuando no caben —móvil—. `app.css?v=85`.
- **Las dos donas, lado a lado también en móvil, más pequeñas**: en «Ambos» (vista por defecto) la fila
  «En qué se va» + «De dónde viene» pasa a dos columnas en móvil con anillos de 168 px y sus centros
  reducidos (valor 18 px); al conmutar la tira a Ingresos o Gastos, la fila vuelve a una columna y la
  dona recupera su tamaño. `app.css?v=83`.
- **Las donas también en móvil**: el Resumen y las vistas de periodo ocultaban los anillos bajo 1001 px
  («en móvil la dona se oculta y la tabla es el único desglose») y mostraban la tabla de desglose
  abierta. La regla que las ocultaba se quita: ahora los rosquitos se ven en móvil igual que en
  escritorio (el toque en un trozo enseña su categoría e importe en el centro), y la tabla del desglose
  queda plegada en todas las vistas, al clic para «vs media», «fijo» y elegir categoría —en móvil ya no
  se abre sola, porque la dona está.
- **Estáticos cacheables de verdad (el bug del Ctrl+F5)**: los ficheros de `/static` se servían sin
  `Cache-Control` y con un ETag calculado solo del contenido, así que un «actualizar forzado»
  (Ctrl+F5) con un `If-None-Match` viejo recibía un 304 y el navegador se quedaba con el JS o CSS de
  otra versión —aunque la plantilla pidiera `summary.js?v=11`. Ahora `/static` responde
  `Cache-Control: public, max-age=31536000, immutable` y sin ETag (se quita el que Starlette calcula
  del contenido): cada `?v=` es una URL distinta que el navegador cachea un año, y un hard-reload
  siempre baja la versión buena.
- **Tendencias: el detalle de una tarjeta se abre debajo de la tira, a anchura completa**: al hacer
  clic en una tarjeta de la tira, su detalle (gráfica, tabla, texto) ya no se abre aplastado dentro de
  su columna sino en un panel a anchura completa justo debajo de la lista de tarjetas, y solo una puede
  estar abierta cada vez: al abrir otra, la anterior se cierra y devuelve su contenido a su tarjeta. La
  fila de tarjetas queda siempre compacta y ordenada. (El acordeón de la ronda anterior no enganchaba
  porque `summary.js` corre en `<head>` y la tira aún no existía; ahora se engancha en
  `DOMContentLoaded`. Y la tarjeta elegida es la abierta **más reciente**, no la primera del DOM: el
  orden del HTML no es el orden de clic.)
- **Tendencias: una tarjeta abierta cada vez, sin descuadres**: al abrir varias tarjetas de la tira a la
  vez, cada abierta se comía la fila entera y el resto se apilaba descuadrado. Ahora solo puede estar una
  abierta: al abrir una, `summary.js` cierra las demás (acordeón), y la tarjeta abierta ocupa su sitio en
  la fila (ya no se extiende a todo el ancho) con la fila alineada arriba, así que las demás tarjetas
  siguen en su taquilla. Si cambias de tema o de paleta con una tarjeta abierta, se cierra después de
  repintar las gráficas (para que la gráfica no se quede en blanco).
- **Fuera los atajos de Tendencias, que se repetían la tira**: la fila de chips («Ahorro e inversión», «Qué
  está cambiando», «Evolución», «Solvencia», «Mapa mes a mes») quedaba pegada a la tira de métricas y tres de
  sus cinco etiquetas repetían las de las tarjetas de encima. Con la tira ahora de primero, las secciones
  plegadas ya no hay que «buscarlas»: se quita la fila y la tira gana aire antes de las KPI (32 px). Los
  anclajes externos (#solvencia desde el Resumen) siguen abriendo su tarjeta. Y el login, que tenía su propio
  buster de app.css desactualizado desde hace varias rondas, sube al 79 con el resto.
- **La tira de métricas de Tendencias, arriba del todo**: «Lectura del modelo», «Evolución», «Solvencia
  estimada», «Dónde se ha ido», «Entra y sale» y «Mapa mes a mes» —seis tarjetas con el dato útil de cada
  sección— suben de sitio: ahora son lo primero tras la cabecera, antes de los atajos y de las tres KPI de
  previsión. Cada tarjeta sigue plegada (al abrir una, ocupa el ancho completo) y los anclajes (#evolucion,
  #solvencia, #mapa…) siguen funcionando.
- **Fuera «Dónde más se gasta» del Resumen (mes y periodo)**: la lista de comercios que se veía siempre
  abajo repetía lo que ya dice la dona de «En qué se va» con sus puntos de color, y la flecha → de cada
  categoría lleva a sus movimientos. Se quita la tarjeta de las dos vistas; «Ritmo del mes» (mes) y
  «Mes a mes» (periodo) quedan a anchura completa. Con ella se va el desplegable por categoría que
  pintaba las subcategorías y los comercios de cada una: las subcategorías se siguen viendo y corrigiendo
  en Movimientos (y las de ingresos, en «De dónde viene»). Los comercios dudosos siguen en Datos →
  Comercios.
- **El desglose del gasto y los ingresos, plegado; fuera la línea que repetía la tabla**: el hover de la
  dona ya enseña categoría/fuente, importe y %, así que la tabla de «En qué se va» y «De dónde viene»
  (mes y periodo) pasa a un plegable «Ver el desglose», al clic para el «vs media», la marca «fijo» y
  elegir categoría; en móvil, donde la dona se oculta, `summary.js` deja la tabla abierta. Y sale del
  summary de «Dónde más se gasta» la línea que repetía la primera fila de su tabla.
- **El saldo de la cuenta sale en el titular, con su evolución**: estaba escondido en la línea gris del
  subtítulo y no se veía («solo aparece el previsto»). Ahora, junto a la cifra grande del veredicto,
  una figura secundaria («Saldo en la cuenta» + valor en display) con una sparkline de su evolución
  (cierre de mes, suma de cuentas, normalizada min-max; verde dominante, el dinero que hay). El
  subtítulo deja de repetirlo. `app.css?v=78`.
- **Trimestre, año y rango también en pareja**: la vista de periodo repite la forma del Resumen del mes —
  «En qué se va» (gasto) y «De dónde viene» (ingresos) lado a lado con dona + leyenda, y «Mes a mes» +
  «Dónde más se gasta» en su propia fila. Y el selector de periodo completo (mes, trimestre, año, rango y
  la lista) ya no queda al final de la página en móvil: baja justo bajo la cabecera, en las dos vistas
  (antes las vistas de periodo no tenían selector en móvil salvo las ‹ ›).
- **Resumen: gastos e ingresos, lado a lado y con la misma forma**: «En qué se va» y «De dónde viene»
  comparten fila y forma (dona + leyenda en las dos). La de ingresos gana su dona por fuente
  (subcategoría: nómina, otros ingresos…), con el total y el número de fuentes en el centro; al
  conmutar Ingresos/Gastos, la tarjeta que queda ocupa el ancho. Los plegables («Ritmo del mes»,
  «Dónde más se gasta») pasan a una fila propia, también en pareja. El periodo (trimestre, año,
  rango) trae la misma forma.
- **El Resumen en escritorio ya no deja un hueco**: «Para mirar» estaba apilado en la columna derecha
  junto a «Lo que viene» (776 px de contenido frente a 520 px de la izquierda, con la gráfica de 12
  meses), y la rejilla estiraba la fila dejando ~350 px en blanco bajo la gráfica. Ahora «Para mirar»
  sale de la columna y ocupa la anchura completa bajo la rejilla: la fila queda pareja (las columnas
  acaban a 50 px una de otra) y la lista de avisos aprovecha el ancho.
- **Tendencias: fila de tarjetas de acceso**: los plegables (aunque fueran rejilla) seguían siendo
  títulos con poca información. Ahora una sola fila de seis tarjetas de acceso —una por detalle—, cada
  una con el número que de verdad sirve: solvencia con la nota grande (`52/100` en display, el número de
  un vistazo), evolución con el mayor cambio mensual (`+121 €/mes · Tarjeta de crédito`), reparto con el
  mayor peso (la categoría top del reparto y su %), entradas/salidas con el ahorro neto medio (`513 € al mes`) y
  mapa con el gasto medio mensual; rótulos de una sola línea para no gastar tinta. Al abrir una tarjeta,
  ocupa el ancho completo. La gráfica de proyección baja de 240 px a 180 px. `app.css?v=75`, `solvency.css?v=3`.
- **El «detalle» de Tendencias ya no es una pared de títulos**: los seis plegables que quedaban (lectura
  del modelo, evolución, solvencia, reparto de 12 meses, entradas/salidas y mapa mes a mes) apilados en
  una columna parecían seis secciones principales idénticas. Ahora viven en una rejilla de dos columnas
  (una en móvil) con título de 17 px —la jerarquía ya no es la de las secciones principales—, bajo el
  rótulo «Más detalle: secciones que se abren al pedirlas»; al abrirse una, ocupa el ancho completo
  (`grid-column: 1 / -1`) para que sus tablas y gráficas respiren. `app.css?v=74`.
- **Tendencias, menos texto y más plegables (divulgación progresiva)**: la página volvía a llenarse de
  prosa y gráficas grandes. Inspirada en las guías de dashboards de finanzas (resumen de un vistazo,
  detalle a petición): «Qué está cambiando» pasa a anchura completa con una sola frase de metodología
  (el resto, en el tooltip de la cabecera); «Lectura del modelo» y «Evolución por categoría» son ahora
  plegables (la evolución se abre sola cuando se llega con `?category=` o su ancla); la gráfica de
  proyección baja a 240 px y su explicación larga («Cómo se proyecta esto») vive en un mini-plegable;
  el intro de «Ahorro e inversión» se queda en tres cifras. Al terminar de interpretar, el plegable de
  la lectura se abre solo. 7 secciones plegadas por defecto; `app.css?v=73`.
- **El ritmo de la proyección ya no lo fija un mes atípico**: la media de los 12 últimos meses completos
  se calcula ahora recortada (se descartan los 2 meses más bajos y los 2 más altos de neto y de inversión,
  `_trimmed_avg`), de modo que una gran inversión o un gasto puntual no decide 10 años de proyección. Con
  menos de 6 meses se sigue usando la media simple. La media de la cuenta es neto − inversión recortados,
  y la media simple queda disponible (`media_simple_cuenta`, `media_simple_inversion`). La sección lo avisa
  en su texto. 1 test nuevo.
- **La proyección de «Ahorro e inversión» ya no inventa dinero**: con la cuenta a 0 la gráfica seguía
  aportando a inversión lo mismo de siempre, aunque ese dinero sale de la propia cuenta, y la inversión
  quedaba sobreestimada y en contradicción con la línea de la cuenta. Ahora cuenta e inversión son el mismo
  dinero (`project_savings` en forecast.py, con la misma regla en la gráfica): cada mes la aportación es
  como mucho saldo + ahorro neto, así que al agotarse la cuenta solo se invierte lo que se ahorra. El texto
  avisa de en cuántos meses se agota y de cuánto se puede invertir desde entonces; el asistente recibe
  `meses_hasta_vaciarse` y `aportacion_mensual_tras_vaciarse`. 2 tests nuevos.
- **La proyección de «Ahorro e inversión» proyecta el saldo real**: la gráfica proyectaba el ahorro
  atribuido a la cuenta (neto − inversión acumulado mes a mes), que con gasto neto negativo queda en
  negativo desde el principio y extrapolaba decenas de miles de euros en negativo a 10 años — una cuenta
  no puede vaciarse más allá de 0. La línea («Saldo real de la cuenta») sale ahora del saldo de cierre
  real de cada mes (`monthly_balances` en forecast.py) y la proyección arranca de él, con **suelo en 0**
  y aviso cuando el ritmo medio la vacía. El texto de la sección distingue el ahorro atribuido del saldo
  real («tu saldo real en la cuenta es hoy X»). Igual en el asistente (`savings_summary`: nuevas claves
  `saldo_real_cuenta` y `cuenta_se_vacia_antes`) y en el prompt del informe. 2 tests nuevos.
- **Tendencias, más simple y jerarquizada**: la página respondía a todo a la vez (12 secciones en 5.188 px,
  la solvencia ocupaba una pantalla entera antes de empezar el contenido). Ahora responde a dos preguntas —
  «qué está cambiando» y «qué viene»— y lo demás es referencia plegada: atajos arriba, 3 KPI (se fue el
  «Ahorro medio al mes», que repetía la sección de Ahorro e inversión), Ahorro e inversión, Qué está
  cambiando + Lectura del modelo, Evolución por categoría, y plegadas: Solvencia (con su nota y banda a la
  vista en el resumen del plegado), Dónde se ha ido el dinero, Lo que entra y lo que sale y el mapa mes a
  mes. Enlace con ancla (`/trends#solvencia` desde el Resumen) abre la sección plegada y aterriza en ella.
  La página mide 3.314 px con todo plegado.
- **Previsión más honesta en Tendencias**: tres mejoras del modelo de previsión del gasto (analytics/trends.py),
  todas deterministas y testeadas. La **banda se ensancha con el horizonte** (√k: el error se acumula mes a
  mes; antes los tres meses previsos compartían la misma banda, demasiado estrecha para el mes 3). El
  **ganador del backtest se elige por RMSE** (castiga los fallos grandes, coherente con la banda; antes era
  el error medio). **Tras un escalón, los métodos ven la serie en su nivel actual**: los meses anteriores al
  salto se elevan al nuevo nivel (antes, la media de 3 y la suavizada quedaban arrastradas hacia el nivel
  viejo y preveían de menos).
- **Sin ficha «Ambos» en la tira del Resumen**: repetía la cifra grande del titular (la previsión a fin de
  mes en el mes en curso; el ahorro en mes cerrado) — dos sitios diciendo lo mismo. La tira queda con
  Ingresos, Gastos e Inversión; Ingresos y Gastos son conmutables: tocar el activo vuelve a «ambos» (la
  vista por defecto). La línea del modo cuenta lo que el titular no dice: «Hasta hoy llevas X» (mes en
  curso) o «Tasa de ahorro X» (mes cerrado). En trimestre/año el ahorro del periodo pasa a esa línea.
- **Elegir periodo aterriza arriba**: al cambiar entre Mes/Trimestre/Año o elegir un mes (tira de barras,
  tabla «Mes a mes», gráficas o desplegable), la vista cambiaba por completo de alto y todo lo leído se
  reacomodaba bajo el cursor (el selector se movía ~56 px y las gráficas ~340 px: «la página se mueve
  sola»). Toda elección de periodo ahora aterriza arriba del nuevo resumen (`show:window:top`, como el
  selector móvil de siempre y como un enlace normal), y la página sube *antes* de insertar el contenido
  nuevo: medido cuadro a cuadro, el paso de una vista a otra es ahora una sola transición sin estados
  intermedios en los que el contenido se reacomode bajo el lector.
- **La inversión, como el resto**: era una línea gris («ahorro X · inversión Y aparte»); ahora es una cuarta
  ficha en la tira de Ingresos / Gastos / Ambos, con su tendencia y el delta frente al mes anterior (o al
  periodo anterior en trimestre/año), y lleva a «Ahorro e inversión» en Tendencias. En escritorio cuatro
  fichas en una fila; en móvil, dos por fila.
- **El selector de periodo no salta de sitio**: en trimestre y año el subtítulo (más largo que el del mes)
  empujaba el selector a una fila aparte, 56 px más abajo; al elegir «Mes» el grupo saltaba esa distancia.
  En escritorio el selector va ahora fijo en la fila del título en las cuatro vistas (el subtítulo cambia
  de línea dentro de su columna): elige el periodo que elijas, el grupo se queda donde estaba.
- **Formulario de Pregunta fijo en móvil**: al leer una conversación larga el campo de preguntar se quedaba
  al final de todo; ahora el formulario se queda fijo sobre la barra inferior y, en pantallas estrechas,
  se apila para que el campo ocupe todo el ancho (el placeholder se cortaba). Placeholder acortado.
- **El sitio no se traduce**: `translate="no"` en `<html>`; en dispositivos con idioma inglés Chrome
  ofrecía traducir la web (solo en español) con un globo encima del contenido.
- **Contraste del coral**: `--accent` pasa de `#ff5a36` a `#ef4b28`; sobre el papel daba 2,9:1 y los objetos
  gráficos que lo usan (contorno de foco, raya de la pestaña activa, barras) necesitan 3:1. Ahora 3,4:1.
- **Cabecera del día fija en Movimientos**: en escritorio ancho, al recorrer la lista la fecha del grupo se
  queda arriba; en pantallas más estrechas y en móvil, como antes.
- **Barra de carga al navegar**: las navegaciones que sustituyen toda la página (hx-boost y filtros al body)
  dibujan una raya fina del acento arriba; los cambios en línea (una fila, una tarjeta) no la muestran.
- **Botón «Actualizar»** en el pie de la barra lateral: vuelve a pedir la página por si hay datos nuevos.
- **Paleta Okabe–Ito opcional para las gráficas** (Ajustes → Colores de las gráficas): hecha para distinguirse
  con cualquier tipo de visión del color; se guarda en el navegador y la de siempre (verdes + coral) sigue
  siendo la predeterminada.
- **Barra inferior móvil**: `aria-current=page` en el enlace activo; volver a tocar la pestaña activa sube el
  scroll arriba (comportamiento de la barra de navegación de M3); `touch-action: manipulation` en los controles
  (sin retardo de doble toque); el toast se anuncia a lectores de pantalla (`role=status`).
- **Tendencia en los KPI del resumen**: sparkline de los últimos meses y delta frente al mes anterior
  («±N % vs <mes>») junto a las cifras de ingresos y gastos.
- **Deshacer la corrección de categoría**: el aviso de confirmación ofrece «Deshacer»; al pulsarlo la clave
  vuelve a su clasificación previa (si había memoria de regla o modelo, se restaura; si no, se re-aplica la
  cascada determinista de reglas) y la página avisa.
- **Veredicto de ritmo en presupuestos**: «Vas X € por encima/debajo de tu ritmo» a fecha de hoy, dicho en
  palabras además del color (no solo color de marca).
- **Cabecera móvil**: «datos hasta 4 dic 2026» ya no se recorta a «datos hasta 4 dic 2…» en pantallas estrechas;
  en móvil se oculta la etiqueta y se ve la fecha entera (la ISO completa sigue en el `title`).
- **Formularios en línea** (límite de presupuesto, categoría de comercio): 40 px de alto en puntero grueso
  (tablet/escritorio táctil), el objetivo táctil mínimo; en escritorio siguen a 36 px.

## 1.39.0 · 2026-12-06

- **Trimestre, año y rango con su tira de barras**: los últimos 8 trimestres, los años con datos o los meses del
  rango, pulsables como en el mes, y los mismos botones Ingresos / Gastos / Ambos en lugar de las cuatro tarjetas.
- **Cambiar de mes o de periodo sin recargar**: tocar una barra, las flechas, el selector o Mes/Trimestre/Año solo
  sustituye el contenido del resumen; no salta arriba, la barra pulsada se marca al momento y el botón atrás
  funciona. El historial ya no guarda copias de las páginas (con importes) en el navegador.
- **«Lo que viene» en el resumen**: gasto previsto del mes en curso y de los tres siguientes con su rango probable,
  lo que más está cambiando, ahorro medio y colchón, con enlace al análisis completo.
- **Solvencia estimada en Tendencias**: nota de 0 a 100 calculada solo con tus movimientos (ahorro, colchón,
  estabilidad de ingresos, meses en rojo e incidencias, peso de los fijos), con su confianza, qué la subiría y
  cómo ha ido mes a mes. Es una estimación propia de moooney: no es la puntuación de ningún banco ni registro.
- Más rápido: el resumen ya no abre la base tres veces por petición para saber si hay datos.
- Arreglos: las gráficas de una página ya no se quedan vivas (ni dan error) al pasar a otra.

## 1.38.1 · 2026-12-06

- **Arreglo: el resumen no se ajustaba bien a móviles grandes o con letra grande** (p. ej. Pixel 9 Pro XL): las
  tablas «En qué se va» y «De dónde viene» ya no se salen de la pantalla ni esconden los importes (los nombres
  largos parten línea), y la cifra grande, los tres botones y la barra inferior escalan con el ancho.

## 1.38.0 · 2026-12-06

- **Resumen nuevo, pensado para el móvil**: tres botones Ingresos / Gastos / Ambos con su cifra y su comparación con
  la media; al pulsar uno, todo el resumen se centra en ese lado (gastos: categorías y comercios; ingresos: de dónde
  viene) y la elección se recuerda mientras dure la sesión.
- **Tira de 12 meses**: barras de ingresos y gastos por mes con la línea de la media de los últimos 6 meses cerrados
  y la previsión del mes en curso en discontinuo. Tocar una barra cambia de mes sin perder la tira ni el modo.
- Menos scroll: el ritmo del mes y la tabla de comercios van plegados en el móvil (abiertos en escritorio), las
  listas largas muestran las primeras y «Mostrar más». En el móvil la portada pasa de unos 4.300 px a unos 2.700.
- Arreglo: el script común ya no se ejecuta dos veces al navegar con htmx (error «Identifier already declared»).

## 1.37.3 · 2026-11-29

- **Ajustes → «Probar vibración»**: vibra 200 ms dos veces y dice si el navegador lo ha aceptado, para saber si la
  vibración al tocar la bloquea el navegador o un ajuste de Android.

## 1.37.2 · 2026-11-29

- **Arreglo: la vibración al tocar no se notaba**: 10 ms es demasiado corto para el motor de un Pixel (ahora 25 ms)
  y se desactivaba con «Quitar animaciones» de Android, que no tiene que ver con vibrar.

## 1.37.1 · 2026-11-29

- **Avisos al móvil con el formato común del homelab**: título «Equipo · Finanzas: qué pasa» (con tildes, en
  RFC 2047), prioridad de ntfy (alta si falla la copia o la vigilancia, normal para avisos nuevos y el recordatorio,
  baja para el informe listo) y etiquetas con emoji y `finanzas`. El equipo sale de `MOOONEY_EQUIPO`.

## 1.37.0 · 2026-11-29

- **Más rápida**: Resumen, Avisos y Tendencias recalculaban y reescribían los recurrentes en cada visita
  (~200 ms de escritura en disco); ahora solo escriben si la detección ha cambiado. El esquema de la base se
  comprueba una vez por proceso, no en cada petición.
- **Se actualiza sola**: cada respuesta lleva la versión del servidor (`X-Moooney-Version`). Tras un despliegue, la
  siguiente navegación carga CSS y JS nuevos, y al volver a la app desde segundo plano se recarga. Ya no hace falta
  reinstalarla (los cambios de icono o color del manifiesto los recoge Android por su cuenta en uno o dos días).
- **Vibración al tocar** botones, enlaces y controles en el móvil (Android). No vibra si el sistema tiene «reducir
  movimiento».

## 1.36.5 · 2026-11-29

- **PWA: el manifiesto solo ofrece los iconos PNG.** Chrome en Android cogía el SVG y nunca descargaba los PNG,
  así que podía instalar moooney como simple acceso directo, que no aparece en «Compartir».

## 1.36.4 · 2026-11-28

- **App en el móvil**: las barras del sistema (estado arriba, navegación abajo) toman el color de la cabecera y de
  la barra inferior en vez de quedar blancas, siguiendo el tema claro u oscuro; la cabecera respeta la zona de la
  cámara. El menú «Más» ya no sale descuadrado («Datos» bajaba por un margen de escritorio) y va en una columna.
- **Arreglo: un Excel subido con un byte corrupto daba error 500** en vez de «dañado» (`zlib.error` y otros fallos
  del zip no se capturaban). Hacía fallar a ratos un test.

## 1.36.3 · 2026-11-28

- **Arreglo: moooney no aparecía al «Compartir» en el móvil** cuando la app de origen manda el Excel como
  fichero genérico (`application/octet-stream`) o sin extensión. Ahora se ofrece también para esos, deduce
  `.xlsx`/`.xls` por los primeros bytes y la validación de siempre descarta lo que no sea un Excel.

## 1.36.2 · 2026-11-28

- **Arreglo: el OFX exportado no cumplía la especificación**: faltaban la fecha del servidor (`DTSERVER`) y el
  saldo final (`LEDGERBAL`). Validado ahora con `ofxtools`, y el QIF con `quiffen`.

## 1.36.1 · 2026-11-28

- **Iconos PNG de 192 y 512 px** para que Chrome y Android den moooney por instalable (el SVG solo no basta en
  todos), y la página guarda el aviso de instalación del navegador para un botón futuro.

## 1.36.0 · 2026-11-28

- **Exportación para Actual Budget y Firefly III** (idea I14 de la auditoría): QIF y OFX del filtro de
  Movimientos (el OFX con un identificador estable por movimiento, así reimportar no duplica) y la
  configuración del Firefly III Data Importer para el CSV (`/transactions/firefly-importer.json`).

## 1.35.0 · 2026-11-28

El resto de ideas de la auditoría de noviembre. Todo opcional y apagado por defecto (ver «Automatización y
conexiones» en el README).

- **Avisos al móvil con ntfy o Gotify** (`MOOONEY_NTFY_URL`): alertas nuevas, fallos y recordatorios, sin cifras.
- **Recordatorio de exportar el extracto** en el Resumen y por aviso cuando los datos tienen más de 35 días.
- **Tareas diarias de la vigilancia**: reintento de pendientes (`MOOONEY_AUTO_RETRY`) e informe del mes anterior
  (`MOOONEY_AUTO_REPORT`).
- **Copia cifrada fuera del servidor**, comprobada (`MOOONEY_OFFSITE_DIR`, `MOOONEY_BACKUP_KEY`;
  `moooney backup --decrypt`). Dependencia nueva: `cryptography`.
- **Segundo factor (TOTP)** en la entrada (`MOOONEY_TOTP_SECRET`, `moooney totp-secret`).
- **Inicio de sesión con Authelia o Authentik** por cabecera de un proxy de confianza.
- **moooney instalable en el móvil**, con «Compartir» un Excel para importarlo.
- **API de totales para Home Assistant** (`/api/summary` con token).
- **Carpeta sincronizada** (Syncthing o SMB) documentada.

## 1.34.0 · 2026-11-28

Ideas de la auditoría de noviembre que no necesitan servicios nuevos ni sacan datos fuera.

- **`/health` comprueba la base** (503 si no se puede abrir) y el compose la usa como healthcheck de la web.
- **Contenedores endurecidos**: sistema de ficheros de solo lectura (salvo volúmenes y `/tmp`), sin
  capacidades y sin escalada de privilegios.
- **Dependabot** avisa cada semana de versiones nuevas de las dependencias, las acciones de CI y la imagen base.
- **Calendario de recurrentes**: en Avisos, «Calendario (.ics)» descarga los cargos e ingresos previstos de los
  próximos tres meses para importarlos en cualquier agenda.

## 1.33.0 · 2026-11-28

Auditoría de noviembre, bloque F (hallazgos que confirmó un solo revisor).

- **Compose con límite de memoria (1 GB) y registros rotados** (3 × 10 MB) en la web y la vigilancia.
- **Sin contraseña, la web solo responde por IP o localhost** (o por los nombres de `MOOONEY_ALLOWED_HOSTS`):
  cierra el DNS rebinding. Con usuario y contraseña no cambia nada.
- **`Content-Security-Policy: frame-ancestors 'none'`** junto a las cabeceras del bloque C.
- **Subir un Excel ya no para la web** mientras se valida, y se rechaza un zip que descomprimido pase de 200 MB.
- **La devolución de una compra resta del gasto de su comercio** en vez de contar como ingreso (se recalcula
  sola al categorizar; tus correcciones mandan).
- **El autocompletado y las sugerencias del asistente no esperan minutos** si el proxy no responde: 8 s y sin
  reintentos.
- **La barrera de anonimización para también** IBAN y tarjetas con guiones o puntos, NIE, teléfonos y correos.
- **La prueba de conexión con el proxy queda en `llm_calls`.**
- **Quitar una regla desde la web devuelve a pendientes** los comercios que solo ella categorizaba.
- **La proyección del ahorro**: la de Python y la de Tendencias usan la misma fórmula; un test la fija con un
  valor conocido.

## 1.32.0 · 2026-11-28

Auditoría de noviembre, bloque E: código y tests.

- **`moooney categorize` hace lo mismo que la web y la vigilancia**: llama a `service.job_categorize` en vez
  de repetir la cascada (≈120 líneas menos). Solo añade `--dry-run`. La CLI respeta `--config` también para
  la taxonomía y las reglas (antes leía siempre `config/`).
- **`moooney budget set` con 0 o negativo quita el presupuesto**, como la web, en vez de guardarlo.
- **Fuera tres funciones sin uso** (`today_or_as_of`, `insight_dicts`, `find_header_row`) y el test de una.
- **El test del acceso comprueba rutas que existen** (reset, subida y exportación).

## 1.31.0 · 2026-11-28

Auditoría de noviembre, bloque D: cifras que salían mal.

- **La liquidación de una tarjeta sin extracto vuelve a contar como gasto.** Antes, importar el extracto de
  una tarjeta daba por cubiertas las liquidaciones de todas; ahora cada una se empareja con su tarjeta por los
  últimos dígitos del concepto.
- **Un mes sin exportar ya no cuenta como completo con 0 €** en las medias, la previsión y el colchón (tampoco
  si falta una sola cuenta).
- **La previsión de fin de mes cuenta cada cargo semanal o quincenal** que queda (80 € a la semana son 240 €,
  no 80 €); igual en los presupuestos y en la alerta de saldo negativo.
- **El saldo actual sale del último movimiento del día** sea cual sea el orden del extracto, y la alerta de
  saldo negativo suma todas las cuentas.
- **Se detectan los cargos duplicados** también con el extracto ordenado del más reciente al más antiguo.
- **Dos compras sueltas con un año entre medias ya no son un gasto fijo anual**: hace falta un importe estable.
- **Las alertas de presupuesto del mes anterior salen** aunque cargues dos meses de golpe.
- **El trimestre o el año anterior solo se comparan si hay datos desde su primer día**, y el 29 de febrero
  ya no se pierde al comparar con un año bisiesto.

## 1.30.1 · 2026-11-28

- **Arreglo: el contenedor sin root no arrancaba**: `uv` no podía crear su caché en el HOME. Ahora va a
  `/tmp/uv-cache`.

## 1.30.0 · 2026-11-28

Auditoría de noviembre, bloque C: seguridad web y despliegue.

- **Límite de intentos en la entrada**: tras 5 fallos en 15 minutos desde la misma IP, hay que esperar.
  Ya no hay espera de un segundo que dejaba la web sin respuesta mientras alguien probaba contraseñas.
- **La cookie de sesión lleva un secreto del servidor** (`MOOONEY_SESSION_SECRET`, creado solo en
  `data/.env`): con una cookie robada ya no se puede averiguar la contraseña sin conexión, y borrar esa línea
  cierra todas las sesiones.
- **Protección CSRF**: lo que cambia algo solo se acepta si viene de la propia web (cabeceras Origin o
  Sec-Fetch-Site del navegador).
- **Cabeceras de seguridad** en todas las respuestas: X-Frame-Options, nosniff y Referrer-Policy.
- **Ajustes ya no admite saltos de línea en una clave** (colaban otras variables en `data/.env`).
- **El texto del modelo en Informe y Tendencias se pinta como Markdown, nunca como HTML suyo.**
- **El CSV exportado neutraliza las fórmulas** (= + - @ al principio de un texto).
- **El contenedor corre sin root** (uid 1000). Si vienes de una versión anterior, las carpetas montadas tienen
  que ser de ese usuario: `sudo chown -R 1000:1000 data config reports`.
- **Imágenes base de Docker fijadas por digest, CI con permisos de solo lectura y acciones fijadas por SHA.**

## 1.29.0 · 2026-11-28

Auditoría de noviembre, bloque B: privacidad.

- **Los nombres de personas ya no entran en las claves de comercio** (y por tanto no llegan a ningún modelo):
  «PAGO A …», «ORDEN DE PAGO A FAVOR DE …», «ABONO DE …», el «Ingreso …» del BBVA y los recibos o ingresos
  cuya clave parece un nombre pasan a «PAGO A PARTICULAR XXXX», «ABONO DE PARTICULAR XXXX» o «PARTICULAR XXXX».
  Las entidades (SL, SA, intereses, ayuntamientos…) y las compras con tarjeta se quedan como estaban.
- **El código de cuatro letras de cada persona lleva una sal local** (`MOOONEY_PARTY_SALT`, creada sola en
  `data/.env`): con la clave ya no se pueden probar nombres candidatos.
- **Las claves guardadas se recalculan solas** cuando cambia la normalización o la sal, conservando las
  categorías y tus correcciones (tabla `meta`).
- **Fuera solo se buscan compras con tarjeta**: nunca recibos, transferencias, pagos ni ingresos.
- **El enriquecimiento web viene apagado en el repo.** Tu elección en la web se guarda en
  `config/enrichment.local.yaml`, fuera de git y de la imagen.
- **El saldo ya no llega al modelo del informe**: el aviso de saldo negativo va sin cifras y el colchón por
  tramos.
- **Un falso positivo de la barrera en un texto de Internet descarta solo ese texto**, no toda la segunda
  opinión, y **las claves con texto de Internet se preguntan de una en una**, para que ese texto no pueda
  cambiar la categoría de otras (prompt injection).

## 1.28.0 · 2026-11-28

Auditoría de noviembre, bloque A: integridad de los datos.

- **Una importación cortada a medias ya no se pierde.** El extracto, sus movimientos y su recuento entran en
  una sola transacción; si algo falla, no queda marcado como importado y se reintenta.
- **La web y la vigilancia de la carpeta ya no chocan.** La base pasa a modo WAL con 30 s de espera, y un
  cerrojo en `data/moooney.db.lock` evita que importen o categoricen a la vez: la web espera; la vigilancia
  lo deja para la vuelta siguiente. «Empezar de cero» desde la CLI también lo respeta.
- **Un Excel dañado no bloquea los demás**, y se ignora el `~$…xlsx` que deja Excel con el libro abierto.
- **La vigilancia ya no aparta los extractos que llegan mientras trabaja**: solo los que fallaron.
- **Las copias de antes de borrar o restaurar ya no se podan** con las diarias.
- **«Revisar extractos solapados» ya no falla** si un movimiento repetido tenía una alerta.
- **Rellenar subcategorías guarda cada comercio según llega** y no bloquea la base minutos.
- **El modelo ya no pisa un «no es duplicado» que marcaste mientras revisaba.**
- **`data/.env` se escribe en un temporal y se renombra**: un corte no lo deja vacío.
- **Se rechazan fechas imposibles** como 2025-02-30 al leer un extracto.

## 1.27.1 · 2026-11-22

- **Arreglo: el usuario y la contraseña puestos en `data/.env` no se leían.** El cargador solo acepta una lista
  de nombres y faltaban `MOOONEY_USER` y `MOOONEY_PASSWORD`; solo funcionaban como variables de entorno.

## 1.27.0 · 2026-11-22

- **Acceso con usuario y contraseña (opcional).** Con `MOOONEY_USER` y `MOOONEY_PASSWORD` en el entorno o en
  `data/.env`, toda la web pide entrar: página de entrada, sesión de 30 días en una cookie firmada y botón
  «Salir». Solo quedan abiertos la entrada, los estáticos y `/health` (para vigilar que responde). Sin esas
  variables todo sigue como antes.

## 1.26.1 · 2026-11-22

- **El asistente no responde con euros de memoria.** Si contesta con cifras sin haber hecho ninguna consulta en
  esa pregunta (las saca del historial o se las inventa), se le pide una vez que consulte y responda con lo
  que devuelva.

## 1.26.0 · 2026-11-22

- **El asistente y la lectura de Tendencias hablan del ahorro.** El asistente tiene una consulta nueva,
  `ahorro`: lo ahorrado desde el primer dato (en la cuenta y aportado a inversión), la media al mes y la
  proyección a los años que se pidan, con interés compuesto solo si el usuario da la rentabilidad. La lectura
  del modelo en Tendencias recibe los mismos agregados (sin proyección) y les dedica una viñeta. Los modelos
  no calculan: la proyección la hace `forecast.savings_summary`.

## 1.25.0 · 2026-11-20

- **Ahorro e inversión en Tendencias**: nueva sección con lo ahorrado desde el primer dato, separado
  en lo que se ha quedado en la cuenta y lo que ha ido a inversión, y la media mensual de cada parte.
  El gráfico sigue hacia delante 5, 10, 20 o 30 años al ritmo medio, con **interés compuesto** sobre
  lo invertido y una línea con «solo lo aportado» para ver cuánto ponen los intereses. La
  rentabilidad la pones tú (4 % por defecto) y puedes indicar lo que valen hoy tus inversiones,
  porque moooney solo ve lo que sale de la cuenta hacia ellas. Se recuerda en el navegador.
- Sustituye al «Saldo proyectado a 12 meses», que además sumaba al saldo lo que iba a inversión. La
  tarjeta «Ahorro medio al mes» de Tendencias pasa a 12 meses y dice cuánto va a inversión, y en el
  Resumen el ahorro enlaza a la nueva sección.

## 1.24.0 · 2026-11-20

Probado contra el modelo real sobre una demo sintética con un escalón, un mes raro y compras puntuales.

- **Tendencias**: un escalón ya no se cuenta además como «pico de temporada» en los meses tras el
  salto, y un mes suelto muy alto (un sofá en agosto) tampoco: un pico tiene que repetirse todos los
  años. El escalón se busca en los últimos 12 meses, no solo en los 6 últimos; antes, un salto de
  hace 7 meses hacía que cada mes nuevo saliera como «mes raro».
- **Lectura del modelo en Tendencias**: cuenta el escalón con sus cifras (antes y ahora), avisa de
  que una subida anual puede venir de un mes raro y llama «puntuales» a las compras que no son de fondo.
- **Asistente**: a «¿cuánto ahorraré en enero?» responde con la previsión (ingresos habituales menos
  gasto previsto, con su rango) en vez de con los datos del mes en curso, y no añade efectos que los
  datos no muestran, como un «extra de Navidad».
- **Informe mensual**: deja de proponer «cancelar la tarjeta de crédito» (es el pago de compras ya
  hechas, no un coste) y de citar referencias inventadas como «el 10 % recomendado».

## 1.23.2 · 2026-11-17

- **Tema claro**: el contador de comercios dudosos junto a la pestaña «Comercios» era blanco sobre
  papel y no se veía; ahora va en gris con fondo. El punto «·» de los meses sin gasto en «Todas las
  categorías, mes a mes» sube de contraste (antes 2,4:1).

## 1.23.1 · 2026-11-17

- **Repaso en móvil**: en Tendencias, «Qué está cambiando» se apila (categoría y previsión arriba, la
  frase debajo a todo el ancho) en vez de estrujar la frase en una columna; el selector de Comercios
  (Dudosos / En Otros / Corregidas / Todas) ya cabe entero; el Historial de Importar no parte las
  palabras letra a letra; los desplegables «↓» tienen 40 px de alto para el dedo.
- **Arreglo**: en «Evolución por categoría» todas las categorías parecían elegidas (también en
  escritorio); ahora solo se rellena la que estás viendo.

## 1.23.0 · 2026-11-17

- **Tendencias, segunda vuelta**: cada categoría dice ahora, además de si sube o baja, si **cambió de
  escalón** («cambió de escalón en julio de 2026: de 103 € a 156 € al mes»: los últimos 3-6 meses quedan
  todos por encima o por debajo de los 6 anteriores) o si tuvo un **mes raro** (uno de los 6 últimos muy
  por encima de lo normal; un pico de temporada conocido no cuenta).
- **Gasto de fondo frente a puntual**: qué parte del gasto, en total y por categoría, va a comercios a
  los que vuelves al menos la mitad de los meses. El resto son compras puntuales. La lectura del modelo
  recibe también estos tres datos.

## 1.22.0 · 2026-11-17

- **Fuera las funciones que ya estaban ocultas**: se borra el código de las etiquetas, los gastos
  compartidos y «la categoría solo de este movimiento» (rutas `/shared` y `/transactions/…/tags|category`,
  `moooney tag`, `analytics/shared.py`, los filtros `tag` y `shared`). El CSV exportado pierde la columna
  `etiquetas`. Las tablas ya no se crean; en una base antigua se quedan como estén y nadie las lee: si
  tenías algo etiquetado, emparejado o con categoría propia, deja de aplicarse.

## 1.21.1 · 2026-11-17

- **Una sola previsión también en el asistente y el informe**: para los meses siguientes ya no reciben
  la cuenta antigua (tres meses iguales), sino el gasto total previsto con su rango, la misma cifra que
  enseña Tendencias. Con menos de 6 meses completos no se da previsión de meses futuros.

## 1.21.0 · 2026-11-17

- **Categorías con tilde**: «Alimentación», «Tarjeta de crédito», «nómina»… se escriben bien en todas las
  pantallas y gráficos. Es solo cómo se enseñan: en la base, en las reglas y en lo que recibe el modelo
  siguen sin tilde, así que no hay nada que migrar.
- **Menú de siete a cinco**: Resumen, Movimientos, Tendencias, Plan y Pregunta, con «Datos» aparte debajo.
  Avisos pasa a ser una pestaña del Resumen y su contador va en «Resumen».

## 1.20.0 · 2026-11-15

Repaso de claridad («menos es más»): cada cifra se calcula de una sola manera y cada cosa se dice en un sitio.

- **Resumen más corto**: con el mes en curso la cifra grande es la **previsión a fin de mes**, no lo
  ahorrado hasta hoy (el día 10, con la nómina cobrada, siempre parecía un buen mes). Debajo, una sola
  lista **«Para mirar»** funde las alertas sin ver, los comercios por revisar y los hallazgos serios, sin
  repetir lo que ya dice una alerta. Salen de la página el «ahorro potencial», los dos gráficos de
  12 meses, el presupuesto y la tarjeta de alertas (siguen en Tendencias, Plan y Avisos).
- **Sin extrapolar el mes a medias**: el diagnóstico ya no multiplica el gasto de unos días por lo que
  queda de mes; solo avisa de la categoría que ya supera un mes normal entero.
- **Una sola previsión de fin de mes**: la proyección de cada presupuesto usa la misma cuenta que la
  previsión general (lo gastado + recurrentes que aún vencen + gasto variable habitual por los días
  que quedan), así Plan y Resumen dejan de dar cifras distintas.
- **Tendencias**: fuera la tabla «Próximos meses» (tres filas iguales y otra previsión distinta) y la
  columna «Tend.» de la rejilla, que contradecía a «Qué está cambiando». En su sitio, el gráfico de lo
  que entra y lo que sale, que estaba en el Resumen.
- **Importar en una pantalla**: queda la zona para arrastrar el Excel, los ficheros y el historial. Los
  cinco pasos numerados desaparecen; la página solo avisa de lo que pide acción (Excel sin importar,
  movimientos sin categoría, comercios dudosos) y los doce botones restantes viven tras «Avanzado».
  El registro de lo que ha salido a modelos e Internet pasa a Ajustes.
- **Movimientos sin lo que nadie usaba**: salen de la pantalla las etiquetas, los gastos compartidos y
  «cambiar la categoría solo de este movimiento» (filtros, aviso fijo, medio menú «···» y la nube de
  etiquetas). No se borra nada: lo que ya estuviera etiquetado, emparejado o con categoría propia se
  sigue viendo, `moooney tag` sigue en la CLI y los gastos compartidos en `/shared`.
- **Plan**: las metas y el «¿qué pasaría si?» van plegados hasta que se usan.
- **Avisos en una lista**: todas las alertas en una sola tabla, lo más serio primero, con el tipo en
  cada fila (antes, una tabla con su cabecera por cada tipo). Qué significa cada aviso va plegado debajo
  y ya no cita la fórmula. Fuera el filtro por nivel y «Marcar el grupo como visto».
- **Movimientos**: a la vista quedan el buscador, el periodo y la categoría; fechas, flujo y cuenta van
  tras «Más filtros», que se abre solo si alguno está en uso.
- **Lenguaje**: los avisos nuevos escriben los importes y las fechas como el resto de la app
  («39,00 €», «8 oct»; los ya guardados conservan su texto). Comercios habla de «comercios», no de
  «claves»; el nivel se llama igual en Resumen y Avisos (importante, aviso, dato); el informe sin
  modelo ya no enseña `[critical]`; el gráfico de categoría no nombra el método de previsión.

## 1.19.0 · 2026-11-15

- **Tendencias con más fondo**: nueva tarjeta «Qué está cambiando» con la tendencia de cada categoría
  (12 meses frente a los 12 anteriores cuando hay dos años; si no, 3 frente a 3 y marcada como
  provisional), los picos de temporada que se repiten y la previsión de los tres meses siguientes
  con su rango. Tres métodos sencillos compiten prediciendo los meses ya conocidos; gana el que
  menos falla y la página enseña su error.
- **Previsión en el gráfico de categoría**: línea discontinua con el rango probable.
- **Lectura del modelo**: el modelo de redacción interpreta esas tendencias a petición. Recibe solo
  la tabla de agregados por categoría, nunca movimientos; queda en la auditoría como `trends`.

## 1.18.0 · 2026-11-15

- **Desplegables que se leen enteros**: el de «Categoría → subcategoría» de Movimientos y Comercios
  tiene un ancho mínimo y ya no sale cortado a ningún ancho de ventana. Por debajo de 1.200 px ceden
  sitio el saldo (Movimientos) y el número de movimientos (Comercios).
- **Móvil**: en Movimientos la categoría ocupa todo el ancho de la fila y los filtros se pliegan tras
  un botón «Filtros»; Comercios deja de desplazarse en horizontal (clave y total arriba, categoría y
  flujo debajo); el formulario de reglas pone un desplegable por línea.
- **«Mostrar más»**: las tablas y listas que pueden crecer (avisos, recurrentes, calendario de cargos,
  presupuestos, fuentes de ingresos, categorías y comercios del periodo, mapa de calor de Tendencias,
  ficheros e historial de Importar, reglas, apartados, etiquetas y grupos de posibles duplicados)
  enseñan las primeras filas y pliegan el resto tras un botón.

## 1.17.1 · 2026-11-15

- **Movimientos en pantallas medianas**: la columna Categoría se quedaba en 87 px (hacia 1.000 px de
  ancho) y el desplegable salía cortado; ahora el concepto cede ancho y la categoría se lee.

## 1.17.0 · 2026-11-15

- **Subcategoría en el mismo desplegable**: en Comercios y en Movimientos la categoría y la subcategoría
  se eligen juntas («Vivienda → alquiler»), en un solo desplegable agrupado por categoría. Antes la
  subcategoría era un segundo desplegable gris en Comercios y no se veía ni se podía cambiar en
  Movimientos. «Solo este» también admite subcategoría.

## 1.16.1 · 2026-11-15

- **Posibles duplicados**: preguntar al modelo «¿es un duplicado?» daba «sí» en casi todos los grupos.
  Ahora se le pregunta qué clase de pago es (periódico, cotidiano, entre personas u ocasional) y el
  veredicto lo pone el código: un pago periódico repetido es probable duplicado; lo cotidiano y el
  dinero entre personas, normal; una compra ocasional, duplicado solo si es del mismo día.

## 1.16.0 · 2026-11-15

- **Posibles duplicados**: página nueva (enlazada desde Movimientos) con los grupos de movimientos
  iguales y cercanos: misma cuenta, comercio e importe con 3 días o menos entre ellos. El botón
  **Revisar con IA** pide al modelo de decisión un veredicto por grupo (probable duplicado, dudoso o
  normal); al modelo solo van el comercio, el tipo de operación, el importe y los días de separación.
  Desde ahí marcas cada movimiento como duplicado o descartas el grupo. Nada se aparta solo.
- **De dónde viene**: el resumen (del mes y de trimestre, año o rango) enseña también los ingresos
  por categoría y subcategoría, con su parte del total y un enlace a sus movimientos.

## 1.15.1 · 2026-11-15

- **Transferencias**: al reconstruir claves, cada clave nueva por destinatario hereda la categoría
  que tenía la clave mezclada, también si la habías corregido tú. Así reconstruir no cambia ningún
  total; después afinas cada destinatario. (En la 1.15.0 se perdía esa corrección.)

## 1.15.0 · 2026-11-15

- **Transferencias**: cada destinatario (y cada ordenante) tiene ahora su propia clave de comercio,
  con un código de cuatro letras en vez del nombre. Antes todas las transferencias enviadas
  compartían una sola clave, y al categorizar el alquiler se llevaba detrás los traspasos a otra
  cuenta. Hay que pulsar **Reconstruir claves** en Importar (o `categorize --rebuild-keys`) para
  aplicarlo a lo ya cargado: las transferencias se vuelven a categorizar por reglas.
- **Movimientos**: en el «···» de cada movimiento, **Solo este** cambia su categoría sin tocar los
  demás del mismo comercio.

## 1.14.0 · 2026-11-15

- **Movimientos**: cada movimiento se puede **borrar** o **marcar como duplicado** desde su botón
  «···». Deja de contar en todo (resumen, presupuestos, avisos, exportación) y no vuelve aunque
  reimportes el extracto. Los apartados se listan al pie de Movimientos y se pueden restaurar.
- **Asistente**: el autocompletado completa lo que escribes en vez de reformularlo (prompt nuevo
  con reglas y ejemplos para el modelo ligero).

## 1.13.4 · 2026-11-15

- **Asistente**: el autocompletado aparece más a menudo. El modelo ligero suele corregir acentos y
  añadir el «¿» al completar, y esas propuestas se descartaban por no empezar igual que lo tecleado;
  ahora la comparación no mira acentos ni signos de apertura.

## 1.13.3 · 2026-11-15

- **Asistente**: al pulsar una propuesta de «¿Quieres decir…?» el campo se vacía (antes se quedaba
  el texto a medias), y las sugerencias para seguir ya no pisan el autocompletado si empiezas a
  escribir nada más llegar la respuesta.

## 1.13.2 · 2026-11-13

- **Asistente**: el autocompletado ya no aparece mientras se espera una respuesta (pasaba al
  pulsar Enter justo después de teclear), y en una conversación vacía las ideas para empezar se
  apartan cuando hay propuestas de autocompletado.

## 1.13.1 · 2026-11-13

- **Asistente**: al borrar lo escrito vuelven las sugerencias para seguir (antes se quedaban los
  botones de «¿Quieres decir…?»), y al recargar la página salen las sugerencias del modelo
  ligero, no las fijas; se guardan en memoria para la última respuesta y no se vuelven a pedir.

## 1.13.0 · 2026-11-13

- **Autocompletado al escribir, con el modelo ligero**: tras una pausa de medio segundo (y al
  menos 4 caracteres), `gemma-4-e2b` propone formas de terminar la frase teniendo en cuenta la
  conversación. Salen como botones bajo el chat («¿Quieres decir…?») y al pulsar uno se envía.
  Queda en `llm_calls` como `chat_complete`.
- Desaparece el desplegable del campo de texto con la lista fija de preguntas.

## 1.12.0 · 2026-11-13

- **El asistente infiere cómo seguir**: tras cada respuesta, el modelo ligero (`gemma-4-e2b`,
  clave `sugerencias` de `llm.yaml`) lee la conversación y propone los siguientes mensajes:
  contesta a lo que el asistente acaba de ofrecer o profundiza en lo último. Las sugerencias
  deterministas salen al momento y se sustituyen cuando llegan las del modelo; si no responde,
  se quedan. Queda registrado en `llm_calls` como `chat_followups`.

## 1.11.2 · 2026-11-13

- Botón **Rellenar subcategorías** en Importar, junto a «Segunda opinión»: lo mismo que
  `moooney categorize --fill-subcategories`, desde la web.

## 1.11.1 · 2026-11-13

- `moooney categorize --fill-subcategories` pregunta al modelo la subcategoría de los comercios
  ya categorizados que no la tienen. Solo cambia la subcategoría: categoría, flujo, origen y
  confianza se quedan como estaban.

## 1.11.0 · 2026-11-13

- **Subcategorías de verdad**: hasta ahora solo las ponían las reglas. El modelo elige ahora la
  subcategoría en una segunda pregunta corta, ya dentro de la categoría decidida (supermercado o
  restaurantes, combustible o peajes…); si esa pregunta falla, la categoría se guarda igual.
  Se corrige a mano en Comercios, bajo la categoría, y corregir solo la categoría ya no borra
  la subcategoría. Al elegir una categoría en el Resumen se ve su reparto por subcategoría.
  Nuevas: «mascotas» en Salud y «regalos» en Ocio. Lo ya categorizado no cambia hasta que se
  vuelva a preguntar al modelo.

## 1.10.2 · 2026-11-13

- **Asistente**: las sugerencias para seguir ya no vuelven a las genéricas cuando la respuesta no
  consulta nada nuevo (siguen el hilo de la última consulta), y las listas que el modelo escribe
  pegadas a un párrafo se muestran como listas.

## 1.10.1 · 2026-11-13

- **Informe sin modelo, en castellano**: el mes por su nombre («octubre de 2026»), importes con
  separador de miles y, si el mes va a medias, dice hasta qué día cuenta. Los informes ya
  guardados no cambian hasta pulsar *Regenerar sin modelo*.
- **Móvil apaisado**: con poca altura, la cabecera y la barra inferior se encogen (iconos y
  nombres en una línea) y el contenido empieza antes.

## 1.10.0 · 2026-11-13

- **Avisos, en una sola página**: Alertas y Recurrentes dejan de ser dos pestañas. Arriba, las
  alertas pendientes; debajo, los recurrentes, lo que ha subido y el calendario de cargos. La
  dirección `/recurring` lleva a esa parte de la página.
- **El asistente propone cómo seguir**: tras cada respuesta aparecen hasta tres preguntas para
  continuar, elegidas según lo que acaba de consultar (si miró recurrentes, propone preguntar
  cuáles han subido) y según la categoría que más se sale de su media; no repite lo ya
  preguntado. Además, el campo de texto autocompleta: al escribir ofrece las preguntas que
  encajan, también por categoría. Todo sin llamar al modelo.
- **Revisión pantalla a pantalla** (12 pantallas en 5 tamaños, de móvil a escritorio ancho):
  el calendario de cargos enseña siempre el saldo que queda (el importe va bajo el nombre); las
  tablas ocupan todo el ancho en tablet; «Lo que te ha subido» ya no parte el nombre palabra a
  palabra en el móvil; la lista de categorías del Resumen es más limpia; decimales con coma
  («0,8 meses»), «1 vez» en singular, el neto de Movimientos con separador de miles y los títulos
  de los grupos de alertas con mayúscula inicial.

## 1.9.0 · 2026-11-13

- **Resumen con más gráficas y que responde**: un anillo reparte el gasto por categoría y, al
  pulsar una (en el anillo o en la lista), toda la página se queda con ella: el *ritmo del mes*
  (gasto acumulado día a día frente al mes anterior, con la frase «a día 10 llevas X, Y más que
  en septiembre a estas alturas»), los comercios donde se va y los 12 meses. *Lo que entra y lo
  que sale* pasa a barras con la línea del ahorro, y pulsar un mes abre su resumen. En trimestre,
  año y rango hay el mismo anillo y una gráfica de ingresos y gastos mes a mes.

## 1.8.3 · 2026-11-12

- **Plan, en una sola página**: Presupuestos y Metas dejan de ser dos pestañas. Arriba, el
  seguimiento del presupuesto del mes; debajo, las metas y el simulador «qué pasaría si». La
  dirección `/goals` lleva a esa parte de la página.

## 1.8.2 · 2026-11-12

- **Compartidos, dentro de Movimientos**: desaparece como página y pestaña. Cada movimiento enseña
  en su fila si es la devolución de un gasto o cuánto le han devuelto, y en «···» se empareja, se
  descarta o se deshace. Un aviso en Movimientos dice cuántos ingresos podrían ser la parte de
  alguien y el filtro *Compartidos* enseña los ya emparejados o los que faltan por revisar (con
  sus propuestas ya abiertas). La dirección `/shared` lleva a ese filtro.

## 1.8.1 · 2026-11-12

- La página *Pipeline* pasa a llamarse *Importar*, como su pestaña en *Datos*. La dirección `/pipeline` no cambia.

## 1.8.0 · 2026-11-12

- **Periodos**: el Resumen ya no es solo mensual. Un selector *Mes · Trimestre · Año · Rango* enseña
  los totales del periodo (ingresos, gastos, ahorro, inversión), cada categoría, el gasto mes a mes y
  los comercios donde más se gasta, frente al periodo anterior equivalente: el trimestre con el
  trimestre anterior, el año con el año anterior y un rango con los mismos días de antes. Si el
  periodo está en curso, el anterior se corta a la misma altura para que la comparación sea justa.
  En Movimientos el filtro de mes pasa a ser de periodo (años, trimestres, meses) y hay *Desde* y
  *Hasta* para un rango libre; Exportar CSV respeta el periodo. El asistente tiene una consulta
  nueva para trimestres, años y rangos.
- **Menos menú**: de trece entradas a siete. *Resumen* (con *Año* dentro, como un periodo más),
  *Tendencias*, *Movimientos* (con *Compartidos*), *Pregunta* (con *Informe mensual*), *Plan*
  (*Presupuestos* y *Metas*), *Avisos* (*Alertas* y *Recurrentes*) y *Datos* (*Importar*, antes
  Pipeline; *Comercios* y *Ajustes*). Las páginas que comparten sección son pestañas dentro de
  ella; no se ha quitado ninguna función y las direcciones de siempre siguen valiendo (`/year`
  lleva al año en el Resumen). En el móvil, «Más» enseña solo lo que no está ya en la barra.
- El calendario de cargos de Recurrentes ya no ensancha la página en pantallas medianas: se
  desplaza dentro de su tarjeta.
- Las flechas de mes (Resumen, Presupuestos, Informe) se paran en el primer y el último mes con
  datos; ya no se puede ir a meses que no han ocurrido, y una dirección con un mes fuera de rango
  vuelve al más cercano que sí tiene datos.

## 1.7.1 · 2026-11-12

- **Móvil**: la navegación pasa a una barra inferior con cuatro accesos (Resumen, Tendencias,
  Movimientos, Pregunta) y «Más», que abre el menú completo por grupos; antes era una tira que se
  desplazaba de lado sin indicarlo. El contenido usa todo el ancho (los márgenes eran de 48 px por
  una regla que anulaba la del móvil), las cifras de cabecera van de dos en dos y los filtros en
  dos columnas iguales. Movimientos, Alertas y Presupuestos dejan de ser tablas que se desplazan
  de lado: cada fila se apila (importe, botón y límite siempre a la vista). Campos a 16 px para
  que iOS no amplíe la página al escribir y controles de 40 px también en los botones pequeños.

## 1.7.0 · 2026-11-11

- **Pregunta**: nueva página con un asistente al que preguntas por tus finanzas («¿cómo voy este
  mes?», «¿qué me ha subido?», «¿dónde recorto 100 €?») y te da consejos. Lo responde el modelo de
  texto (qwen3.8), pero las cifras no las calcula él: elige entre once consultas deterministas
  (resumen del mes, categorías, comercios, un comercio mes a mes, recurrentes y subidas,
  presupuestos, alertas, diagnóstico, previsión, año y metas), moooney las calcula y el modelo
  redacta con lo que le devuelven. Solo ve totales por mes, categoría y comercio, nunca movimientos
  sueltos; cada respuesta dice qué ha consultado y cada llamada queda en la auditoría. Recuerda la
  conversación hasta que pulsas *Nueva conversación*; *Empezar de cero* la borra. También desde la
  terminal: `moooney ask "¿cómo voy este mes?"`.
- El diagnóstico con el mes a medias deja claro que la media es «hasta ese día» y que el ahorro
  posible es una extrapolación («si el resto del mes sigue igual…»).

## 1.6.0 · 2026-11-11

- **Metas y «qué pasaría si»**: nueva página *Metas*. Apuntas cuánto quieres juntar, cuánto llevas y
  para cuándo, y te dice cuándo llegas a tu ritmo de ahorro y, si no llegas a tiempo, cuánto haría
  falta al mes. El simulador recorta la parte variable de tus categorías o da de baja recurrentes y
  recalcula al momento el ahorro al mes y al año y la fecha de cada meta. Las metas se guardan en la
  base: entran en las copias y *Empezar de cero* las conserva.
- **Resumen del año**: nueva página *Año*. Ingresos, gastos, ahorro e inversión del año, cada
  categoría frente al año anterior y el gasto mes a mes con la categoría que más pesó; dice cuál fue
  el mes más caro y el más barato. Si el año está en curso, el anterior se corta en el mismo día para
  que la comparación sea justa.
- **Gastos compartidos**: nueva página *Compartidos*. Si pagas una cena de 80 € y te devuelven 20 €
  por Bizum, emparejas la devolución con el gasto y el mes cuenta 60 € de restaurantes, no 80 € de
  gasto más 20 € de ingreso. Propone los emparejamientos que cuadran como reparto a partes iguales
  («entre 4») o del mismo puñado de días; cada propuesta se acepta, se descarta («no es una
  devolución») o se deshace después.
- **Reglas desde la web**: *Comercios → Tus reglas* crea una regla sin tocar YAML: «si la clave
  empieza por / contiene» un texto, a una categoría y subcategoría. Mientras escribes enseña a qué
  claves afectaría (y cuáles no cambian por estar corregidas a mano); al guardar se aplica en el acto
  y vale para los extractos futuros. Se guardan en `config/rules.web.yaml`, fuera de git.
- **Recibos que suben**: *Recurrentes* abre con «Lo que te ha subido»: cada recibo más caro que antes,
  el precio de antes y el de ahora, y cuánto supone al año. Distingue la cuota fija que cambia de
  precio (de 12,99 € a 15,99 €, y se sigue viendo aunque pasen meses) del recibo variable que va al
  alza (la luz, con sus tres últimos recibos un 15 % por encima de los anteriores). Las alertas
  *subida de precio* y la nueva *recibo al alza* salen una vez por subida, no en cada cobro, y se
  retiran solas si el precio vuelve.
- **Copias de seguridad de la base**: la vigilancia guarda una copia al día y *Empezar de cero* otra
  antes de borrar, en `data/backups/` (nuevo ajuste `paths.backups_dir`); se conservan las 14 más
  recientes. Se hacen con la API de copia de SQLite, así salen coherentes aunque la web esté
  escribiendo. `moooney backup` copia ahora, `--list` las enseña y `--restore <fichero>` vuelve a
  una (antes guarda la base actual). En *Pipeline → Mantenimiento* se ve la última y hay un botón
  *Hacer copia ahora*.

## 1.5.5 · 2026-11-09

- **Cheques y pagarés**: una regla nueva clasifica los ingresos de cheques y pagarés (ENTREGA DE
  DOCUMENTOS PARA SU COMPENSACION, INGRESO DE CHEQUE, REMESA DE PAGARES…) como *Ingresos → otros
  ingresos* sin preguntar al modelo. Si era dinero tuyo de otra cuenta, corrígelo a traspaso en
  *Comercios*. Para aplicarla a lo ya categorizado: `moooney categorize --refresh-rules`.

## 1.5.4 · 2026-11-09

- La demo de GitHub Pages enseña *Empezar de cero* en *Pipeline → Mantenimiento*, con el botón
  desactivado y una nota.
- Los botones desactivados ya no se aclaran con opacidad: pasan al gris de texto más claro permitido,
  así que siguen en 4,5:1 de contraste en los dos temas.

## 1.5.3 · 2026-11-08

- **Empezar de cero**: *Pipeline → Mantenimiento → Borrar movimientos y extractos* (o `moooney reset
  --yes`) borra todos los movimientos, las importaciones, los Excel de la carpeta de entrada y lo
  calculado con ellos (alertas, recurrentes, informes, etiquetas). Se conservan la memoria de
  comercios con tus correcciones, los presupuestos, las claves y la configuración, así que lo que
  vuelvas a subir sale categorizado al instante. Para confirmarlo hay que escribir BORRAR.
- Nuevo ajuste `paths.reports_dir` (por defecto `reports`): los informes en Markdown ya no se escriben
  en una ruta relativa fija, y la demo guarda los suyos en su propia carpeta.

## 1.5.2 · 2026-11-08

- **Excel antiguos (.xls)**: se leen los extractos en formato Excel 97-2003 (algunos bancos y la
  exportación de la tarjeta los dan así), tanto copiados a la carpeta como subidos desde la web. Antes
  se rechazaban con «formato .xls no soportado».
- **Movimientos nuevos de comercios ya conocidos**: heredan la categoría de la memoria de comercios al
  importarse. Antes se quedaban sin categoría si el comercio se había categorizado en una importación
  anterior (la cascada solo pregunta por comercios nuevos); basta con volver a importar o categorizar.

## 1.5.1 · 2026-11-08

- **Extractos de la tarjeta de crédito**: se reconoce el Excel de la tarjeta del Santander («Fecha
  operación», «Concepto», «Importe» como «-4,99€», «Divisa»; sin saldo). Las compras entran como
  «COMPRA EN …» en una cuenta «tarjeta» y cuentan una a una; la liquidación mensual de la cuenta
  deja de contar como gasto en los meses que cubre el extracto de la tarjeta, así que nada se cuenta
  dos veces y los meses sin extracto de tarjeta siguen contando la liquidación.
- **Extractos que se solapan**: un movimiento ya cargado no vuelve a entrar aunque el banco escriba
  distinto el concepto en otro informe (se compara cuenta, fecha, importe y saldo). Y dos movimientos
  idénticos del mismo día ya no se quedan en uno: se cuentan (dos cafés iguales en la tarjeta, o un
  cargo, su devolución y otra vez el cargo en la cuenta).
- **Reparar lo ya cargado**: *Pipeline → Mantenimiento → Revisar extractos solapados* (o `moooney
  dedupe --apply`) quita las copias que entraron dos veces y relee los Excel de la carpeta para
  recuperar los movimientos que faltaban.
- Un Excel que no se puede leer ya no bloquea la importación de los demás, y la subida desde la web
  rechaza en el acto un formato que no reconoce ningún perfil, sin dejarlo en la carpeta.
- **La vigilancia de la carpeta (`moooney watch`) ya no se cae**: un Excel que no se puede leer se
  aparta por su hash y no vuelve a lanzar la pipeline cada vuelta (vuelve a probarse si el fichero
  cambia), y cualquier otro error de una vuelta se informa y se reintenta en la siguiente. Antes, en
  el contenedor, un fichero ilegible dejaba el servicio `watch` reiniciándose en bucle.

## 1.5.0 · 2026-11-08

- **Los trabajos cuentan qué hacen**: la tarjeta de un trabajo enseña sus etapas (subir → importar →
  categorizar → alertas), qué está haciendo ahora, cuánto lleva (p. ej. 12 de 40 comercios, con barra)
  y el tiempo. Al terminar, la página recarga sola sus cifras, pasos, ficheros e historial: ya no hace
  falta pulsar F5. Un indicador en la barra lateral se ve desde cualquier página y, si el trabajo
  acaba mientras miras otra, un aviso lleva al resultado. Los botones que lanzan trabajos se
  desactivan mientras hay uno en marcha, la subida muestra su porcentaje y el panel se trae a la vista
  al lanzar un trabajo desde abajo.

## 1.4.0 · 2026-11-08

- **Subir Excel desde la web**: en *Pipeline* se arrastran o eligen uno o varios Excel y se importan y
  categorizan en el acto, sin tocar la carpeta. Se guardan en la carpeta de entrada con nombre saneado,
  sin pisar nada (un fichero idéntico no se duplica; otro con el mismo nombre recibe (2)), y se rechazan
  los que no son Excel, los de más de 20 MB y los dañados, que antes habrían bloqueado la importación.

## 1.3.0 · 2026-11-07

- **Modo oscuro**: botón en el pie de la barra lateral (icono en móvil) que alterna automático, oscuro y claro;
  automático sigue al sistema y la elección se guarda en el navegador. Todos los colores del CSS pasan a
  variables, el tema oscuro las redefine con contraste ≥ 4,5:1 en todo el texto, y los gráficos leen texto,
  rejilla y paleta del tema y se repintan al cambiarlo.
- El autor del paquete usa el correo privado de GitHub.

## 1.2.0 · 2026-11-07

- **Preparación para repo público**: la URL del proxy sale del repo (`LITELLM_BASE_URL` manda sobre `base_url`
  de `config/llm.yaml`, que queda como marcador; también en `.env.example`, `opencode.json` y el script de prueba
  de Clef). Nuevo `config/rules.local.yaml`, ignorado por git y cargado antes que `rules.yaml`, para las reglas
  que retratan al usuario; las generales se quedan con marcas y cadenas. Las cifras reales de `docs/DESIGN.md`
  pasan a proporciones.
- **README para quien clona**: requisitos, sección *Modelos* (los tres papeles, cómo apuntar a otro servidor
  como Ollama, `decider: qwen` sin Clef-Flash, prioridad de URL y clave), paso de reglas propias, aviso de
  que la web no tiene autenticación, limitaciones y cómo contribuir sin datos reales.
- **Demo pública en GitHub Pages** (https://scavero.github.io/moooney/): nuevo comando `moooney snapshot` que
  guarda la web de la demo como páginas estáticas de solo lectura. Meses, filtros generados, gráficos y CSV
  funcionan; lo que escribe muestra un aviso. Se genera sin nada del entorno (ni claves, ni URL del proxy, ni
  reglas locales) y la publica el flujo `pages.yml` en cada push a main. Las navegaciones por JavaScript de las
  plantillas pasan por un `go()` común.

## 1.1.5 · 2026-11-07

- **Móvil y barra lateral**, a partir de una crítica de diseño del Resumen: por debajo de 1000 px el diagnóstico va a
  una columna con el impacto bajo el texto (antes la cifra reservaba 150 px y el título caía palabra por palabra),
  y la cabecera es una fila compacta con marca y navegación desplazable, sin el pie. En la barra lateral, el pie
  «local» y el contador de alertas cumplen 4,5:1 (antes 2,2:1 y 3,1:1).

## 1.1.4 · 2026-11-06

- **Informe, Pipeline y Ajustes** con el mismo criterio de legibilidad: subtítulos y notas como frases, navegación
  de mes de Informe como en Resumen, aviso de «no disponible» con la marca ámbar en vez de un color suelto, botones
  del stepper y del panel de trabajo a 40 px, mantenimiento de categorización plegado con explicación, tablas de
  Pipeline con la misma densidad que Comercios, etiquetas en los campos de clave, «opcional» en peso 400 y el texto
  largo de Ajustes a 16 px.

## 1.1.3 · 2026-11-06

- **Alertas** con el mismo criterio de legibilidad: filtros de nivel y «Pendientes / Con las vistas» como
  controles segmentados (los chips salían todos en verde desde el cambio de Movimientos), cada grupo como tabla
  con cabecera (nivel, fecha, qué pasa, acción), el comercio o la categoría en peso 500 al inicio del mensaje y
  aviso propio cuando un filtro no devuelve nada.

## 1.1.2 · 2026-11-06

- **Recurrentes y Presupuestos** con el mismo criterio de legibilidad: en Recurrentes, control «Activos / Con
  inactivos», tabla de cinco columnas con categoría y estabilidad bajo la clave, subida de precio marcada en ámbar
  y el calendario como tabla con cabecera y saldo restante. En Presupuestos, mes y día en el subtítulo, navegación
  de mes como en Resumen, seguimiento en cinco columnas con «gastado de límite» bajo la barra, campos con
  etiqueta y la página a una columna por debajo de 1400 px para que la tabla no se corte.

## 1.1.1 · 2026-11-06

- **Comercios y Tendencias** con el mismo criterio de legibilidad: en Comercios, barra de progreso de la cola,
  la dudosa marcada en ámbar junto a la categoría actual y la tabla de claves en cinco columnas (origen, última
  fecha y resumen web bajo la clave). En Tendencias, cabeceras en las tablas, el porcentaje junto a la categoría
  y notas al pie como texto secundario legible.

## 1.1.0 · 2026-11-06

- **Legibilidad**: pesos 400/500/700 en vez de 300/200 (las fuentes vendorizadas ya eran variables), grises y
  coral de texto que cumplen contraste 4,5:1, texto base de 16 px, controles de 40 px. Resumen con el mes como
  título, pendientes como botones y diagnóstico plegado a cinco puntos. Movimientos en cuatro columnas,
  agrupados por día con total, y un desplegable «···» con flujo, origen, etiquetas y cuenta.
- **Dudosas sin revisar a mano**: tipo de operación en lo que ve el modelo, `categorize --retry-dudosas`
  (el decider vuelve a preguntar con el tipo de operación y el resumen web) y `categorize --second-opinion`
  (el modelo de texto revisa por lotes; sustituye solo con confianza ≥ 0,7). Botones en *Pipeline*.
- **Comercios**: la cola de revisión es la página: clave como titular, evidencia (últimos movimientos,
  categoría actual, resumen web), sugerencias con tecla, tabla completa plegada; por defecto solo las claves
  que importan (≥ 2 movimientos o ≥ 30 €).
- **Resumen**: cifra de ahorro neto y veredicto en una frase; KPIs en una línea con saldo y colchón;
  diagnóstico con los euros primero.
- **Multibanco**: perfiles en `settings.yaml` (`banks:`), cabecera detectada por columnas, Excel del BBVA.
- **Varias cuentas**: saldo = suma del último saldo de cada cuenta; filtro y columna de cuenta en Movimientos.
- **Etiquetas** libres en movimientos sueltos, con filtro, totales, CSV y comando `tag`.
- **Exportar CSV** desde Movimientos y comando `export`; tarea programada documentada; licencia MIT; CI.
- **Ajustes** en la web: la clave del proxy (y Google Places) se pega en la página y se guarda en `data/.env`,
  con prueba de conexión (`GET /models`) e interruptor de modo offline. La CLI y la web leen `data/.env` y
  `./.env` sin depender de variables del sistema; el entorno del proceso, si existe, sigue mandando.
- Revisión UX de toda la interfaz: etiquetas humanas, fechas cortas, chips, totales del filtro, calendario
  de cargos, marca «hoy» en presupuestos, alertas por grupo, stepper en Pipeline.

## 1.0.0 · 2026-10-11

Primera versión completa. Todo corre en local; a los modelos (autoalojados) solo van claves de
comercio limpias o agregados mensuales.

- **Ingesta** de los Excel exportados del Santander: limpieza a CSV, deduplicación por huella y
  carga en SQLite. `inspect` comprueba un fichero sin leer valores.
- **Categorización en cascada** por clave de comercio: reglas → memoria → embeddings → Clef-Flash
  (modelo de decisión). Tus correcciones mandan sobre todo lo demás.
- **Enriquecimiento externo opcional** (Nominatim, SearXNG, DuckDuckGo, Google Places) para las
  claves que siguen dudosas, con vista previa de las consultas y auditoría en `web_calls`.
- **Analítica determinista**: métricas mensuales, recurrentes, presupuestos (mediana de meses
  completos), ocho alertas, diagnóstico con impacto en €/mes, previsión a fin de mes y a tres meses,
  colchón y saldo proyectado.
- **Informe mensual** con consejos redactados por el modelo de texto a partir de agregados; versión
  determinista sin modelo.
- **Web local** (FastAPI + HTMX) con todo lo anterior: resumen, tendencias, movimientos con
  exportación a CSV, comercios con cola de revisión, recurrentes, presupuestos, alertas, informe y
  pipeline. Demo sintética por defecto mientras no haya datos propios.
- **CLI** con el mismo alcance, `watch` para vigilar la carpeta y `docker compose` para empaquetarlo.
- 140 tests con datos sintéticos; integración continua con ruff, pytest y build de la imagen.

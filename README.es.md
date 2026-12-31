<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-oscuro.svg">
    <img src="docs/img/logo-claro.svg" alt="moooney" width="260">
  </picture>
</h1>

**moooney, con tres oes. Sabe cómo acabarás el mes. Tus datos no salen de casa.**

[![ci](https://github.com/scavero/moooney/actions/workflows/ci.yml/badge.svg)](https://github.com/scavero/moooney/actions/workflows/ci.yml)
[![licencia MIT](https://img.shields.io/badge/licencia-MIT-0e3b2e)](LICENSE)

[English](README.md) · **Castellano**

Lo normal es saber cómo ha ido el mes cuando ya ha terminado. moooney te lo dice cuando aún puedes hacer algo: le das el
extracto de tu banco y te enseña en qué se va el dinero, cómo acabará el mes y qué te ha subido. Funciona en tu ordenador, y
nada sale de él si tú no lo decides.

<img src="docs/img/portada.svg" width="100%" alt="moooney: tus cuentas, claras, y tus datos en casa. Lee el extracto del banco y dice en qué se va el dinero, prevé cómo acabará el mes y contesta preguntas con una IA que funciona en tu ordenador. Gratis y de código abierto.">

**[Pruébalo en el navegador](https://moooney.app/demo/)**, sin instalar nada. Los vídeos y la demo usan
datos inventados.

<img src="docs/img/tira-saldo.svg" width="100%" alt="">

## Tu mes, en una frase

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro-fija.jpg">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-resumen-claro-fija.jpg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro.webp">
  <img src="docs/img/clip-resumen-claro.webp" width="100%" alt="moooney en uso: el puntero lee el saldo día a día, el pasado y el previsto, y luego elige categorías de gasto y la página las sigue">
</picture>

«Vas camino de ahorrar 45 € este mes». Debajo está el porqué: tu saldo día a día, los próximos 30 días con tu nómina y tus
recibos en su sitio, y el recorrido del dinero de la nómina a cada categoría. Pulsa una y la página se queda con ella.
También te avisa de recibos que suben, cargos duplicados y presupuestos que se van a pasar.

## Qué está cambiando

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-tendencias-fija.jpg">
  <img src="docs/img/clip-tendencias.webp" width="100%" alt="La página Tendencias: ingresos, gastos y ahorro mes a mes y, después, qué categorías suben o bajan y cuánto se prevé en cada una el mes que viene, con su rango">
</picture>

Mira lo que entra y lo que sale, mes a mes. Después, categoría por categoría, qué sube, qué baja y qué esperar el mes que
viene, siempre con un rango en lugar de una sola promesa.

<details>
<summary>Cómo se calculan las tendencias</summary>

- **Solo meses completos.** Medio mes nunca cuenta como un mes barato.
- **Lo comparable con lo comparable.** Los 12 últimos meses frente a los 12 anteriores: así la Navidad o el verano no engañan.
  Con menos de dos años de datos compara 3 meses con 3 y dice que es provisional. Necesita al menos 6.
- **Un nivel nuevo no es un mes raro.** Si un gasto lleva tres meses o más por encima, o por debajo, te dice desde cuándo. Si fue
  un mes suelto fuera de lo normal, te dice eso.
- **La previsión se gana el puesto.** Tres métodos sencillos intentan predecir meses que ya se conocen y se usa el que menos se
  equivoca. De sus propios fallos sale el rango, que busca acertar 8 de cada 10 veces.

</details>

## Tu solvencia, de 0 a 100

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-solvencia-fija.jpg">
  <img src="docs/img/clip-solvencia.webp" width="100%" alt="La solvencia estimada, 72 sobre 100, sus cinco factores y cómo se calcula cada uno">
</picture>

Cuánto ahorras, cuántos meses aguantaría tu colchón, lo estables que son tus ingresos, cuántas veces acabas en rojo y cuánto se
llevan los gastos fijos. Ves lo que aporta cada cosa, cómo se calcula y qué subiría la nota. Es una estimación propia de
moooney con los movimientos que importas, no la puntuación de ningún banco.

## Tus inversiones, frente a la inflación

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-inversiones-fija.jpg">
  <img src="docs/img/clip-inversiones.webp" width="100%" alt="La página Inversiones: un fondo frente al IPC mes a mes, y a dónde llegaría en cinco años">
</picture>

Ganar un 2 % cuando los precios suben un 3 % es perder. moooney compara tus fondos con el IPC mes a mes y te enseña a dónde
llegarías en unos años si sigues así, con la rentabilidad que tú supongas. Aportar más dinero nunca cuenta como ganancia.

## IA local, si la quieres

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-pregunta-fija.jpg">
  <img src="docs/img/clip-pregunta.webp" width="100%" alt="Alguien pregunta si puede permitirse un viaje de 600 € y la respuesta da el saldo de antes y de después, el ahorro previsto este mes y el gasto probable del que viene">
</picture>

<sub>En este vídeo, las palabras del modelo están guionizadas. Las cifras son las de la app: moooney las ha consultado, calculado y
puesto en su sitio con los datos de la demo.</sub>

**El modelo pone las palabras. Las cuentas las hace código corriente, y se comprueban.** Cada importe de una respuesta tiene que
salir de lo que ha calculado moooney; si no, la respuesta no se enseña.

El modelo es opcional y puede funcionar en tu propio ordenador, con [Ollama](https://ollama.com),
[LM Studio](https://lmstudio.ai) o [llama.cpp](https://github.com/ggml-org/llama.cpp). Así, nada de lo que preguntas sale de él.
También vale cualquier servicio compatible con la API de OpenAI: se elige en *Ajustes* ([cómo](docs/GUIA.md#modelos)). Sin modelo
te quedas sin *Pregunta*, y los comercios y cargos repetidos de los que moooney duda los decides tú.

<details>
<summary>Qué recibe el modelo y qué no recibe nunca</summary>

| Para qué sirve | Qué recibe | Qué no recibe nunca |
|---|---|---|
| Proponer la categoría de un comercio que moooney no conoce | El nombre limpio del comercio, el tipo de operación, su importe medio, cuánto aparece y, si activas las consultas, lo que se haya encontrado de él en Internet | El concepto original del banco ni un nombre que pueda ser de una persona: va tapado |
| Decir si un cargo repetido es normal | Lo mismo, con el importe exacto y los días de separación | Tu número de cuenta |
| Responder a tus preguntas | Tu pregunta y totales por mes, categoría o comercio | Tu saldo ni lo que valen tus inversiones: deja un hueco y lo rellena la app |

</details>

<img src="docs/img/tira-reparto.svg" width="100%" alt="">

## Con el extracto de tu banco

<table>
  <tr>
    <td width="74%">
      <picture>
        <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-importar-fija.jpg">
        <img src="docs/img/clip-importar.webp" alt="Importar el extracto de un banco que moooney no conoce: lee las columnas, comprueba que los saldos cuadran, pide el nombre de la cuenta y lo importa">
      </picture>
    </td>
    <td>
      <picture>
        <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-movil-fija.jpg">
        <img src="docs/img/clip-movil.webp" alt="El Resumen en el móvil">
      </picture>
    </td>
  </tr>
</table>

Excel, CSV, PDF con texto que se pueda seleccionar, Norma 43, OFX, QIF, MT940 y CAMT.053. Te enseña cómo ha entendido el fichero antes de guardar nada, pone categoría a
cada comercio y te pregunta solo los que duda. Lo que corriges vale para siempre.

## Empezar

En un Mac con Intel, haz solo el paso 1 y sigue en **Con Docker**, más abajo. Lo es si en el menú Apple → *Acerca de este Mac* pone «Intel».

1. **Abre la terminal.** Windows: pulsa la tecla Windows, escribe `PowerShell` y pulsa Intro. Mac: Cmd+espacio, escribe
   `Terminal` y pulsa Intro. Linux: Ctrl+Alt+T.
2. **Instala [uv](https://docs.astral.sh/uv/)**, que pone Python él solo. Si ya lo tienes, ponlo al día (`uv self update`,
   o tu gestor de paquetes) y ve al paso 4. Si no, copia la línea de tu sistema, pégala y pulsa Intro (en Linux se pega
   con Ctrl+Mayús+V).

   Windows:

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

   Mac:

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   Linux:

   ```bash
   wget -qO- https://astral.sh/uv/install.sh | sh
   ```

3. **Cierra la terminal y abre otra.**
4. **Arranca moooney.** La primera vez tarda un poco. Deja la terminal abierta mientras lo usas.

   ```bash
   uvx --managed-python --from https://github.com/scavero/moooney/archive/refs/heads/main.zip moooney web
   ```

   Se abre el navegador; si no, entra en http://127.0.0.1:8765. Sube tu primer extracto o mira antes la demo. Empieza
   en el idioma de tu navegador, si moooney lo tiene.

**Para parar**, pulsa Ctrl+C en la terminal. **Para volver otro día**, abre la terminal y pega la orden del paso 4: tus
datos siguen ahí y, si hay versión nueva, la baja sola. Necesita Internet ([cómo arrancarlo sin conexión](docs/GUIA.md#actualizar)).

**Con Docker** ([cómo instalarlo](https://docs.docker.com/get-started/get-docker/)), en un PC o en una Raspberry Pi de
64 bits, sin clonar (una descarga de unos 90 MB). En Windows y Mac instala **Docker Desktop** y ábrelo antes de seguir;
en Linux, Docker Engine. En Windows PowerShell, escribe `curl.exe` en lugar de `curl`:

```bash
curl -o compose.yml https://raw.githubusercontent.com/scavero/moooney/main/docs/compose.yml
docker compose up -d
```

Luego entra en http://127.0.0.1:8765. Para parar, `docker compose stop`; para volver, `docker compose up -d`.

**Para ver o cambiar el código:** `git clone https://github.com/scavero/moooney.git` y, dentro de la carpeta,
`uv run moooney web`.

La **[guía de uso](docs/GUIA.md)** explica cómo descargar el extracto de cada banco, conectar un modelo, recibir
avisos en el móvil y el resto de opciones.

<img src="docs/img/tira-dos-veces.svg" width="100%" alt="">

## Por qué fiarse de las cifras

<img src="docs/img/cifras.svg" width="100%" alt="moooney en cifras. 140 de 145 extractos públicos de bancos, bien leídos: 114 a la primera y 26 más tras corregir el lector. 67 monedas, y dos distintas nunca se suman. Más de 900 pruebas en cada cambio.">

Una app de dinero que se equivoca es peor que no tenerla. Los importes, las previsiones y los textos con cifras salen
de código normal, no de un modelo, y las pruebas los comprueban así:

- **Cada cifra se calcula dos veces.** Una prueba inventa un extracto, hace las cuentas aparte y al céntimo, y las
  compara con lo que enseñan Resumen, Movimientos, Plan, Tendencias y Avisos
  ([`test_coherencia.py`](tests/test_coherencia.py)).
- **Los rangos aciertan lo que dicen.** Donde la app promete «8 de cada 10 veces», 1.800 series inventadas, de seis meses
  a tres años, comprueban que así es de media en cada uno de los tres meses previstos. En la clase de gasto más difícil,
  el que va a la deriva, acierta 73 de cada 100 ([`test_trends.py`](tests/test_trends.py)).
- **El lector se mide con extractos ajenos.** De 145 ficheros públicos que no había visto, leía bien 114 a la primera y 140
  después de corregirlo ([cambios de la 2.3.0](CHANGELOG.md)). Esos ficheros no están en el repositorio, así que esta no se
  puede repetir; [las que sí](docs/RELIABILITY.md) (en inglés).
- **Dos monedas nunca se suman.** Lleva 67; si el fichero no deja claro cuál es, te lo pregunta
  ([`test_monedas.py`](tests/test_monedas.py)).
- **El flujo cuadra.** Lo que entra es igual a lo que sale, también cuando hay devoluciones o gastas de lo ahorrado
  ([`test_graficos.py`](tests/test_graficos.py)).
- **Nada se cuenta dos veces.** Puedes subir extractos que se solapan, y la compra con tarjeta y su cobro a fin de
  mes cuentan una sola vez.

## Cómo funciona

Está hecho con FastAPI, Jinja, HTMX, Chart.js y SQLite, sin paso de compilación. La web no carga nada de terceros.

<details>
<summary>El recorrido de un extracto</summary>

```mermaid
flowchart LR
    X["Extracto<br/>del banco"] --> I["Lectura y<br/>limpieza"] --> C["Categorías<br/>reglas, memoria y,<br/>si hace falta, un modelo"] --> A["Cálculos<br/>previsión, recibos,<br/>presupuestos, avisos"] --> W["Web local"]
    I --> D[("SQLite")]
    C --> D
    D --> A
```

Los diagramas están en [ARQUITECTURA.md](docs/ARQUITECTURA.md) y el motivo de cada decisión, en
[DISENO.md](docs/DISENO.md).

</details>

## Privacidad

- La web escucha solo en tu ordenador. Para abrirla a tu red hay usuario, contraseña y segundo factor.
- Tus datos, tus claves y tus informes quedan fuera de git y de la imagen de Docker.
- Un filtro rechaza cualquier texto con forma de IBAN, tarjeta o referencia antes de enviarlo a un modelo, y todo lo
  que sale queda apuntado y a la vista en *Ajustes*.
- Las consultas a Internet son opcionales: qué es un comercio dudoso, el precio de tus fondos y el IPC. Sale solo ese
  nombre o ese código.
- `MOOONEY_OFFLINE=1` corta toda salida.

El detalle, en la [guía](docs/GUIA.md#privacidad).

## Límites

- Santander y BBVA están probados con extractos reales. Los demás se leen y se comprueban en *Importar*: la primera vez,
  míralo antes de aceptar.
- Un PDF escaneado o con contraseña no se puede leer. Si tu banco da también Excel o CSV, es más seguro.
- Cada moneda va aparte: si subes un extracto en otra, se abren cuentas para ella y cambias en el menú. No se convierten ni hay un
  total conjunto. La inflación, solo de la UE, Islandia, Noruega, Suiza, Reino Unido y Estados Unidos, y si tus cuentas van en la moneda del país.
- Es para una persona y un ordenador: no hay cuentas de usuario ni sincronización.

## Desarrollo

```bash
uv run pytest
uv run ruff check .
uv run moooney web --reload
```

Cada push pasa ruff, las pruebas y la construcción de la imagen, y publica la demo. Los cambios de cada versión están en
[CHANGELOG.md](CHANGELOG.md) y las normas del código, en [AGENTS.md](AGENTS.md).

## Comunidad

Estos documentos están en inglés; puedes escribir en castellano.

- [Añade tu banco](docs/ADD_YOUR_BANK.md) y [cómo colaborar](CONTRIBUTING.md). Los issues y pull requests son bienvenidos.
  **No adjuntes nunca extractos ni capturas reales.**
- [Hoja de ruta](docs/ROADMAP.md), [qué tan fiable es](docs/RELIABILITY.md) y
  [cuándo te conviene otra herramienta](docs/COMPARISON.md).
- [Seguridad](SECURITY.md) y [código de conducta](CODE_OF_CONDUCT.md).

moooney se ha hecho con ayuda de IA. Un dueño humano decide qué entra y las pruebas se pasan en cada cambio.

## Licencia

[MIT](LICENSE).

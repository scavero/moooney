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

Finanzas personales en tu ordenador. Le das el extracto del banco y te dice a dónde se va el dinero, cómo
acabarás el mes y qué recibos te han subido. Nada sale de tu ordenador, salvo lo que tú
decidas enviar.

<img src="docs/img/portada.svg" width="100%" alt="moooney: tus cuentas, claras, y tus datos en casa. Lee el extracto del banco y dice en qué se va el dinero, prevé cómo acabará el mes y contesta preguntas con una IA que funciona en tu ordenador. Gratis y de código abierto.">

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro-fija.jpg">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-resumen-claro-fija.jpg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro.webp">
  <img src="docs/img/clip-resumen-claro.webp" width="100%" alt="moooney en uso: el puntero lee el saldo día a día, el pasado y el previsto, y luego elige categorías de gasto y la página las sigue">
</picture>

**[Pruébalo en el navegador](https://scavero.github.io/moooney/)**, sin instalar nada. Los vídeos y la demo usan
datos inventados.

<img src="docs/img/tira-saldo.svg" width="100%" alt="">

## Qué hace

- **Responde primero.** Cada mes abre con una frase: «Vas camino de ahorrar 47 € este mes». Debajo está el porqué.
- **Prevé el saldo.** Dibuja los próximos 30 días con tu nómina, tus recibos y tu gasto habitual, y señala el punto
  más bajo.
- **Enseña el recorrido del dinero**, de la nómina a cada categoría. Pulsa una y toda la página se queda con ella.
- **Vigila por ti**: recibos que suben, cargos duplicados, ingresos que no llegan, presupuestos que se van a pasar.
- **Compara tus inversiones con el IPC**, mes a mes, que es lo que hay que superar.
- **Pone categoría a cada comercio** y te pregunta solo los que duda. Lo que corriges vale para siempre. Lee el
  extracto de tu banco en Excel, CSV, Norma 43, OFX, QIF, MT940 o CAMT.053, y te enseña cómo lo ha entendido antes de guardar nada.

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

<img src="docs/img/tira-reparto.svg" width="100%" alt="">

## Empezar

Necesitas [git](https://git-scm.com/) y [uv](https://docs.astral.sh/uv/), que instala Python por su cuenta. Vale
igual en Windows, Linux y macOS.

```bash
git clone https://github.com/scavero/moooney.git
cd moooney
uv run moooney web
```

Abre http://127.0.0.1:8765. Mientras no haya datos tuyos verás la demo; al importar tu primer extracto, desaparece.
Con Docker, `docker compose up -d` en la misma carpeta.

Para usarlo sin clonar: `uvx --from git+https://github.com/scavero/moooney moooney web`. Tus datos van a tu carpeta de
usuario, y al arrancar te dice dónde.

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

```mermaid
flowchart LR
    X["Extracto<br/>del banco"] --> I["Lectura y<br/>limpieza"] --> C["Categorías<br/>reglas, memoria y,<br/>si hace falta, un modelo"] --> A["Cálculos<br/>previsión, recibos,<br/>presupuestos, avisos"] --> W["Web local"]
    I --> D[("SQLite")]
    C --> D
    D --> A
```

El modelo es opcional y lo pones tú en *Ajustes*: uno en tu equipo, con Ollama por ejemplo, o cualquier servicio compatible
con la API de OpenAI. Hace solo dos cosas: proponer la categoría de un comercio que la app no conoce y redactar las
respuestas de *Pregunta*. Recibe nombres de comercio limpios, importes y totales del mes; nunca el concepto original
del banco, tu saldo ni tu cuenta. Sin modelo, todo lo demás funciona.

Está hecho con FastAPI, Jinja, HTMX, Chart.js y SQLite, sin paso de compilación, y la web no carga nada de terceros. Los
diagramas están en [ARQUITECTURA.md](docs/ARQUITECTURA.md) y el motivo de cada decisión, en [DESIGN.md](docs/DESIGN.md).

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
- Una moneda por instalación: la fija tu primer extracto, y otro en una distinta se rechaza en vez de sumarse mal. La inflación, solo de
  la UE, Islandia, Noruega, Suiza, Reino Unido y Estados Unidos, y si tus cuentas van en la moneda del país.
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

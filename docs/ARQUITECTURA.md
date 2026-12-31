# Arquitectura de moooney

[English](ARCHITECTURE.md) · **Castellano**

Diagramas en Mermaid: GitHub los renderiza al abrir este fichero. Para verlos en local, cualquier
editor con vista previa de Markdown y Mermaid (VS Code con la extensión "Markdown Preview Mermaid
Support") o [mermaid.live](https://mermaid.live).

## 1. Flujo de datos de extremo a extremo

Qué entra, por qué etapas pasa y dónde se guarda cada cosa.

```mermaid
flowchart LR
    subgraph entrada["Entrada manual"]
        XLSX[("data/excel/<br/>Excel, CSV, Norma 43, OFX, QIF, CAMT.053, MT940 o PDF,<br/>copiada a mano o subida en Importar")]
    end

    subgraph f1["Ingesta (sin IA)"]
        DETECT["detect.py<br/>SHA-256 del fichero"]
        PARSE["leer.py<br/>banco conocido, formato o perfil aprendido;<br/>comprueba saldos, IBAN → ****NNNN"]
        ASIS["perfil.py<br/>banco nuevo: propone y<br/>la persona confirma en la web"]
        LOAD["load.py<br/>clave (cuenta|fecha|importe|saldo),<br/>repeticiones contadas"]
        CSV[("data/clean/*.csv")]
    end

    subgraph f2["Categorización"]
        NORM["normalize.py<br/>concepto → clave de comercio<br/>(un Bizum, con el tema de su nota)"]
        CASCADE["pipeline.py<br/>reglas → parecidos → modelo"]
        ONE["overrides<br/>corrección de un solo movimiento"]
        REVIEW["review<br/>corrección manual (source=user)"]
    end

    subgraph f25["Enriquecimiento (opcional)"]
        QUERY["query.py<br/>clave limpia, sin región,<br/>sin personas"]
        PROV["providers.py<br/>Nominatim → SearXNG → DuckDuckGo → Google Places"]
        ROUND2["runner.py<br/>segunda ronda con el modelo<br/>solo si mejora la confianza"]
    end

    subgraph f3["Analítica (sin IA)"]
        RECUR["recurring.py<br/>periodo, importe, próxima fecha"]
        METRICS["metrics.py<br/>ingresos, gastos fijos/variables,<br/>ahorro, categorías vs histórico"]
        BUDGET["budgets.py<br/>propuesta (mediana -10 %),<br/>seguimiento y proyección"]
        ALERTS["alerts.py<br/>8 detectores por reglas,<br/>dedup por clave"]
    end

    subgraph f45["Web e informe"]
        GUI["web/ (FastAPI + HTMX)<br/>resumen, movimientos, comercios,<br/>presupuestos, avisos, importar"]
        INS["insights.py + forecast.py + trends.py<br/>diagnóstico, tendencias, previsión con banda<br/>(lo escribe la app, sin modelos)"]
        SCORE["score.py · Solvencia estimada<br/>nota propia 0-100, 5 factores (6 con la deuda declarada) y topes<br/>(determinista, sin modelos, no escribe)"]
        REPORT["report/advice.py<br/>informe con consejos<br/>(lo escribe la app, sin modelos)"]
        WATCH["ingest/watch.py<br/>vigilancia de la carpeta"]
    end

    DB[("data/moooney.db<br/>SQLite")]

    XLSX --> DETECT --> PARSE --> LOAD
    PARSE -. "no lo conoce" .-> ASIS -. perfil .-> PARSE
    PARSE --> CSV
    LOAD --> DB
    DB --> NORM --> CASCADE --> DB
    DB --> REVIEW --> DB
    DB --> ONE --> DB
    CASCADE -. "confianza < 0,6<br/>o categoría Otros" .-> QUERY --> PROV --> ROUND2 --> DB
    DB --> RECUR --> DB
    DB --> METRICS
    DB --> BUDGET --> DB
    RECUR --> ALERTS
    BUDGET --> ALERTS --> DB
    DB --> GUI --> DB
    METRICS --> INS --> GUI
    METRICS --> SCORE --> GUI
    INV["investments.py · Inversiones frente al IPC<br/>precios (FT, quefondos) e IPC del país (INE, Eurostat, ONS, BLS) por enrich/markets.py"] --> GUI
    INS --> REPORT --> DB
    WATCH --> DETECT

    classDef todo fill:#eee,stroke:#999,color:#666,stroke-dasharray: 4 3
```

Con varias monedas, este recorrido se repite entero para cada una, con su base y sus carpetas en `data/monedas/<código>/`; la primera se queda en `data/`.
`espacios.py` da los `Settings` de cada una, y quien los recibe no sabe que hay más. En la web los elige el middleware en cada petición (`elige_moneda` y
`aqui()`, en `web/app.py`); en la terminal, `--moneda`; en `watch`, una vuelta por moneda. Todas comparten el cerrojo de la primera (`Settings.cerrojo`).

Cada base lleva su moneda (`meta.moneda`, en `monedas.py`) y su país (`meta.pais`, en `pais.py`), que decide las reglas de comercios y el IPC.

**Versión de la base.** `repo.connect` mira `PRAGMA user_version` contra `ESQUEMA` (`db/repo.py`). Si la base es anterior, la copia en
`backups/` y después aplica `schema.sql` y `_migrate`; si no puede copiarla o es más nueva que el programa, no la abre ni la toca.

## 2. Cascada de categorización

Cada **clave de comercio** (no cada transacción) baja por esta cascada una sola vez. El
resultado se guarda en la tabla `merchants` con su fuente, y la fuente manda al recategorizar:
`user > rule > embedding > clef_web > clef > llm`.

**Temas de Bizum.** `normalize.py` busca en la nota palabras de una lista cerrada y añade el tema a la clave (`BIZUM RECIBIDO RESTAURANTES`); del resto de la
nota no queda nada en ella. `categorize/bizum.yaml` dice qué categoría es cada tema. Con dudas, va sin tema.

**Un solo movimiento.** Lo que el usuario corrige en un movimiento suelto, o en todos los Bizum con la misma nota, va en `overrides`, por su huella. Los
disparadores de `schema.sql` lo aplican y manda sobre lo del comercio.

```mermaid
flowchart TD
    KEY["Clave de comercio nueva<br/>(p. ej. CAFETERIA GATO AZUL)"]
    MEM{"¿Ya está en<br/>merchants?"}
    RULES{"¿Casa con una regla<br/>del país?<br/>(propias: rules.local y rules.web;<br/>Bizum: categorize/bizum.yaml;<br/>España: config/rules.yaml;<br/>otro: categorize/paises/)"}
    EMB{"¿Se parece (≥ 0,92)<br/>a una clave user/rule?<br/>(si hay embeddings)"}
    CLEF["Modelo<br/>state: clave + importe medio redondeado<br/>+ nº apariciones + intervalo<br/>preguntas: category, flow_type, is_recurring"]
    CONF{"¿confianza ≥ 0,6<br/>y no es Otros?"}
    ENR{"¿enriquecimiento<br/>activado?"}
    WEB["Consulta externa<br/>→ resumen + tipo de lugar<br/>→ el modelo otra vez"]
    SAVE[("merchants + propagación<br/>a transactions")]
    REV["Cola de review<br/>(corrección manual)"]

    KEY --> MEM
    MEM -- sí --> SAVE
    MEM -- no --> RULES
    RULES -- "sí · source=rule · conf 1,0" --> SAVE
    RULES -- no --> EMB
    EMB -- "sí · source=embedding" --> SAVE
    EMB -- no --> CLEF --> CONF
    CONF -- "sí · source=clef" --> SAVE
    CONF -- no --> ENR
    ENR -- no --> REV
    ENR -- sí --> WEB
    WEB -- "mejora · source=clef_web" --> SAVE
    WEB -- "no mejora" --> REV
    REV -- "source=user · conf 1,0" --> SAVE
```

## 3. Fronteras de privacidad: qué sale de dónde

Los movimientos no salen de tu equipo. Este diagrama marca las tres zonas y qué cruza cada frontera.
Si tu servidor de modelos es de un tercero, lo que cruza la primera lo recibe él.

```mermaid
flowchart LR
    subgraph local["Tu equipo"]
        direction TB
        RAW[("Excel, CSV limpio, SQLite<br/>conceptos, importes, saldos, IBAN")]
        ANON["llm/anonymize.py<br/>rechaza IBAN, 8+ dígitos,<br/>grupos tipo tarjeta, saldos"]
        LOG1[("llm_calls<br/>modelo, propósito, tokens, hash")]
        LOG2[("web_calls<br/>proveedor, consulta, estado")]
    end

    subgraph org["Tu servidor de modelos (opcional: en tu equipo o de un tercero)"]
        TXT["modelo principal<br/>categorías, asistente<br/>y segunda opinión"]
        EMB["embeddings<br/>(opcional)"]
    end

    subgraph internet["Internet (opcional, apagado de serie)"]
        NOM["Nominatim (OSM)"]
        SX["SearXNG<br/>(el tuyo)"]
        DDG["DuckDuckGo"]
        GP["Google Places<br/>(solo con clave)"]
        MKT["Precios de fondos (FT, quefondos)<br/>e IPC (INE, Eurostat, ONS, BLS)"]
        NTFY["Avisos al móvil (ntfy o Gotify)<br/>solo si pones la dirección"]
    end

    RAW -- "claves de comercio +<br/>importe medio redondeado a decenas<br/>+ nº apariciones" --> ANON
    ANON --> TXT
    ANON --> EMB
    RAW -- "asistente: la pregunta y el resultado<br/>de cada consulta (totales por mes,<br/>categoría o comercio; JSON ≤ 6k chars)" --> ANON
    TXT --> LOG1
    ANON -- "solo la clave de comercio limpia<br/>(sin importes, fechas, personas)" --> NOM
    ANON --> SX
    ANON --> DDG
    ANON --> GP
    RAW -- "ISIN o nombre del fondo confirmado;<br/>código del país" --> MKT
    RAW -- "textos genéricos, sin cifras<br/>ni comercios" --> NTFY
    SX --> LOG2
    MKT --> LOG2
    EMB --> LOG1
    NOM --> LOG2
    DDG --> LOG2
    GP --> LOG2

    style internet fill:#fff3e0,stroke:#e65100
    style org fill:#e8f5e9,stroke:#2e7d32
    style local fill:#e3f2fd,stroke:#1565c0
```

Lo que **nunca** cruza ninguna frontera: el IBAN, los saldos, las fechas de movimientos sueltos y los conceptos
originales. Los nombres que pueden ser de una persona se tapan (`llm/tapados.py`): en recibos, transferencias y Bizum, todo el que no parezca una empresa; si el
banco no dice qué operación es, los que llevan un nombre de pila conocido. El importe exacto de un cargo va al modelo al revisar posibles repetidos y, en
*Pregunta*, cuando es el único de un comercio en el mes: el total es ese importe. De menos de 28 días no recibe comercios, y de menos de 7, nada.
`MOOONEY_OFFLINE=1` bloquea las dos fronteras a la vez, y los avisos al móvil.

La demo pública de GitHub Pages no cruza ninguna de estas fronteras: la genera `moooney snapshot` en
GitHub Actions a partir de la base sintética de `demo.py`, con solo los YAML versionados y sin claves
ni servidor de modelos en el entorno. Ningún dato de esta máquina entra en ella.

En *Ajustes*, sin dirección escrita, *Probar* busca un servidor en el propio equipo (Ollama, Ollama visto desde Docker o LM Studio; `web/service.py`)
y comprueba que el modelo elegido sepa usar herramientas y que Ollama le deje leer bastante texto; si hay uno de decisión, que conteste como tal. Las monedas comparten esta configuración.
Con el servidor en el propio equipo (`es_local`, en `llm/client.py`) se pregunta de una en una y se espera lo que tarda en cargar el modelo.

## 4. Idiomas

El castellano del código es la clave de cada traducción. `idioma.py` elige el idioma (`MOOONEY_IDIOMA`, en *Ajustes*), lee el catálogo
`src/moooney/idiomas/<código>/LC_MESSAGES/moooney.po` y escribe cifras y fechas con Babel. Las plantillas usan `_()` y `ngettext()`;
`summary.js` lleva su propia `_()` con las frases que la página le pasa. Lo que lee un modelo se escribe siempre en castellano
(`escribe_en("es")`).

Todas las páginas están en inglés. `test_idioma.py` las dibuja y falla si queda texto sin traducir, también si lo escribe la hoja de estilos
(`content:`).

**Línea de órdenes.** La ayuda de cada orden y de cada opción va en `help=N_("…")`, no en el docstring, que el extractor no ve. `cli.py` traduce el árbol
entero de una vez cuando Typer lo construye (`_traduce_ayuda`), tras leer el idioma de `data/.env` si no está en el entorno. `test_ordenes.py`
falla si algo se queda en castellano.

**Categorías.** Una categoría es una clave en castellano (`Alimentacion`) y no cambia nunca: va así en la base, las reglas, los presupuestos, los
formularios, las direcciones, los ficheros exportados y lo que lee un modelo. `nombre_categoria` (`categorize/taxonomy.py`), que en las plantillas
es el filtro `categoria`, la traduce allí donde se pinta. No se cambian palabras en el HTML ya escrito: un comercio puede llamarse «Ocio». Una
categoría que añada el usuario se enseña tal cual. A *Pregunta* se le da la lista de claves con el nombre que ve el usuario.

**Comercios.** Su nombre no se traduce. Las claves que escribe la propia app («Nómina», «Bizum enviado», «Transferencia a particular»…) sí, y solo
al enseñarlas: `legible`, en `nombres.py`. El buscador de *Comercios* sigue buscando por la clave.

**Demo.** En otro idioma los importes son los mismos y cambian los nombres inventados (`EN_INGLES`, en `demo.py`). `moooney snapshot` deja el
castellano en `demo/` y cada otro idioma en su carpeta (`demo/en/`), con un enlace entre las dos copias de cada página.

**Presentación.** La página de la raíz es `presentacion.html`, con las imágenes de `docs/img`: en inglés en la raíz y en castellano en `es/`. Las
direcciones que tenía la demo cuando estaba en la raíz y en `en/` llevan a la nueva (`mudanza.html`).

A un modelo se le habla siempre en castellano y con cifras «1.234,56 €», que es como se comprueban; solo se le pide la respuesta en el idioma de la
página. Las cifras se cambian de formato después de comprobarlas (`a_castellano` y `al_idioma`, en `llm/ocultos.py`).

Al añadir o cambiar una frase, se sacan todas y se traducen las nuevas (`msgstr ""`):

```bash
uv run pybabel extract -F babel.cfg --sort-by-file --no-wrap --add-location=file -o data/moooney.pot src/moooney
uv run pybabel update -i data/moooney.pot -d src/moooney/idiomas -D moooney --no-wrap --no-fuzzy-matching --ignore-obsolete
```

Un idioma nuevo empieza igual, con `pybabel init -l <código>` en lugar de `update`, y no pide tocar código.

## 5. Módulos y tablas

```mermaid
flowchart TB
    subgraph cli["cli.py (typer)"]
        C1[inspect] --- C2[ingest] --- C3[status] --- C4[merchants] --- C5[categorize] --- C6[enrich] --- C7[review] --- C8[eval-modelo]
        C9[metrics] --- C10[recurring] --- C11[budget] --- C12[alerts] --- C13[web] --- C14[demo] --- C15[report] --- C16[watch] --- C17[backup] --- C18[reset] --- C19[ask]
        C20[dedupe] --- C21[snapshot] --- C22[export] --- C23[totp-secret]
    end

    subgraph src["src/moooney/"]
        BASE["raíz<br/>config · envfile · espacios · monedas · pais<br/>idioma · dinero · nombres<br/>automation · export · demo"]
        ING["ingest/<br/>detect · leer · tablas · columnas · formatos · valores<br/>perfil · operaciones · parse_santander · parse_pdf<br/>letras_pdf · tabla_pdf · banks<br/>load · upload · reset · watch"]
        CAT["categorize/<br/>normalize · keys · rules · web_rules · taxonomy<br/>embed · pipeline · reask · second_opinion · evaluate<br/>bizum.yaml · paises/"]
        ENRM["enrich/<br/>settings · query · providers · runner · markets"]
        ANA["analytics/<br/>periods · recurring · metrics · budgets · alerts<br/>insights · trends · forecast · price_changes<br/>yearly · period_summary · goals · duplicates · score · investments"]
        REP["report/<br/>advice"]
        CHAT["chat/<br/>tools · agent · followups"]
        WEB["web/<br/>app · auth · queries · graficos · service · jobs<br/>snapshot · templates · static"]
        LLM["llm/<br/>client · anonymize · decide · ocultos"]
        DBM["db/<br/>schema.sql · repo · memoria · backup · lock"]
    end

    subgraph tablas["SQLite · data/moooney.db (una por moneda)"]
        T1[(imports)]
        T2[(transactions)]
        T3[(merchants)]
        T19[(overrides)]
        T4[(merchant_embeddings)]
        T5[(merchant_enrichment)]
        T6[(llm_calls)]
        T7[(web_calls)]
        T8[(recurring)]
        T9[(budgets)]
        T10[(alerts)]
        T11[(reports)]
        T14[(goals)]
        T15[(chat_messages)]
        T16[(transactions_removed)]
        T18[(duplicate_reviews)]
        T20[(bank_profiles)]
        T21[(import_profiles)]
        T22[(investments)]
        T23[(investment_prices)]
        T24[(cpi)]
        T25[(meta)]
    end

    BK[("data/backups/<br/>copias de la base")]

    subgraph cfg["config/*.yaml"]
        Y1[settings]
        Y2[categories]
        Y3[rules · rules.local y rules.web ignorados]
        Y4[llm]
        Y5[enrichment]
        Y6[budgets · ignorado]
    end

    cli --> ING & CAT & ENRM & ANA & WEB & REP & CHAT
    WEB --> ING & CAT & ENRM & ANA & REP & CHAT
    REP --> ANA & LLM
    CHAT --> ANA & LLM
    CAT --> LLM
    ENRM --> LLM
    ING & CAT & ENRM & ANA & LLM --> DBM --> tablas
    DBM -- "watch una al día · antes de actualizar o borrar" --> BK
    Y1 --> ING
    Y2 & Y3 --> CAT
    Y4 --> LLM
    Y5 --> ENRM
    Y6 --> ANA

    classDef todo fill:#eee,stroke:#999,color:#666,stroke-dasharray: 4 3
```

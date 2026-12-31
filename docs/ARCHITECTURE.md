# moooney architecture

**English** · [Castellano](ARQUITECTURA.md)

The code, its comments and the database are in Spanish. The [glossary](#glossary) at the end gives the words you will meet most.

Diagrams are written in Mermaid: GitHub renders them when you open this file. To see them locally, use any editor with a
Markdown and Mermaid preview (VS Code with the "Markdown Preview Mermaid Support" extension) or [mermaid.live](https://mermaid.live).

## 1. End-to-end data flow

What comes in, which stages it goes through and where each thing is stored.

```mermaid
flowchart LR
    subgraph entrada["Manual input"]
        XLSX[("data/excel/<br/>Excel, CSV, Norma 43, OFX, QIF, CAMT.053, MT940 or PDF,<br/>copied by hand or uploaded in Import")]
    end

    subgraph f1["Ingestion (no AI)"]
        DETECT["detect.py<br/>SHA-256 of the file"]
        PARSE["leer.py<br/>known bank, format or learned profile;<br/>checks balances, IBAN → ****NNNN"]
        ASIS["perfil.py<br/>new bank: proposes, and<br/>the person confirms on the web"]
        LOAD["load.py<br/>key (account|date|amount|balance),<br/>repeats are counted"]
        CSV[("data/clean/*.csv")]
    end

    subgraph f2["Categorisation"]
        NORM["normalize.py<br/>bank description → merchant key<br/>(a Bizum, with the topic of its note)"]
        CASCADE["pipeline.py<br/>rules → similar names → model"]
        ONE["overrides<br/>correction of a single transaction"]
        REVIEW["review<br/>manual correction (source=user)"]
    end

    subgraph f25["Enrichment (optional)"]
        QUERY["query.py<br/>clean key, no region,<br/>no people"]
        PROV["providers.py<br/>Nominatim → SearXNG → DuckDuckGo → Google Places"]
        ROUND2["runner.py<br/>second round with the model,<br/>kept only if confidence improves"]
    end

    subgraph f3["Analytics (no AI)"]
        RECUR["recurring.py<br/>period, amount, next date"]
        METRICS["metrics.py<br/>income, fixed/variable spending,<br/>savings, categories vs history"]
        BUDGET["budgets.py<br/>proposal (median -10 %),<br/>tracking and projection"]
        ALERTS["alerts.py<br/>8 rule-based detectors,<br/>deduplicated by key"]
    end

    subgraph f45["Web and report"]
        GUI["web/ (FastAPI + HTMX)<br/>overview, transactions, merchants,<br/>budgets, alerts, import"]
        INS["insights.py + forecast.py + trends.py<br/>diagnosis, trends, forecast with a range<br/>(written by the app, no models)"]
        SCORE["score.py · Estimated solvency<br/>own 0-100 score, 5 factors (6 with declared debt) and caps<br/>(deterministic, no models, writes nothing)"]
        REPORT["report/advice.py<br/>report with advice<br/>(written by the app, no models)"]
        WATCH["ingest/watch.py<br/>folder watcher"]
    end

    DB[("data/moooney.db<br/>SQLite")]

    XLSX --> DETECT --> PARSE --> LOAD
    PARSE -. "unknown to it" .-> ASIS -. profile .-> PARSE
    PARSE --> CSV
    LOAD --> DB
    DB --> NORM --> CASCADE --> DB
    DB --> REVIEW --> DB
    DB --> ONE --> DB
    CASCADE -. "confidence < 0.6<br/>or category Otros" .-> QUERY --> PROV --> ROUND2 --> DB
    DB --> RECUR --> DB
    DB --> METRICS
    DB --> BUDGET --> DB
    RECUR --> ALERTS
    BUDGET --> ALERTS --> DB
    DB --> GUI --> DB
    METRICS --> INS --> GUI
    METRICS --> SCORE --> GUI
    INV["investments.py · Investments vs inflation<br/>prices (FT, quefondos) and the country's CPI (INE, Eurostat, ONS, BLS) via enrich/markets.py"] --> GUI
    INS --> REPORT --> DB
    WATCH --> DETECT

    classDef todo fill:#eee,stroke:#999,color:#666,stroke-dasharray: 4 3
```

With several currencies, this whole path is repeated for each one, with its own database and folders in `data/monedas/<code>/`; the first one stays
in `data/`. `espacios.py` gives the `Settings` of each, and whoever receives them does not know there are others. On the web the middleware picks them
on every request (`elige_moneda` and `aqui()`, in `web/app.py`); in the terminal, `--moneda`; in `watch`, one round per currency. All of them share the
lock of the first one (`Settings.cerrojo`).

Each database has its currency (`meta.moneda`, in `monedas.py`) and its country (`meta.pais`, in `pais.py`), which decides the merchant rules and the
inflation index.

**Database version.** `repo.connect` compares `PRAGMA user_version` with `ESQUEMA` (`db/repo.py`). An older database is first copied to `backups/`
and then gets `schema.sql` and `_migrate`; if it cannot be copied, or it is newer than the program, it is not opened or touched.

## 2. Categorisation cascade

Each **merchant key** (not each transaction) goes down this cascade only once. The result is saved in the `merchants` table with its source, and the
source decides who wins when categorising again: `user > rule > embedding > clef_web > clef > llm`.

**Bizum topics** (Bizum is Spain's phone-to-phone payment). `normalize.py` looks in the note for words from a closed list and adds the topic to the key
(`BIZUM RECIBIDO RESTAURANTES`); nothing else from the note stays in it. `categorize/bizum.yaml` says which category each topic is. When in doubt, no topic.

**A single transaction.** What the user corrects on one transaction, or on every Bizum with the same note, goes to `overrides`, by its fingerprint. The
triggers in `schema.sql` apply it, and it wins over the merchant's category.

```mermaid
flowchart TD
    KEY["New merchant key<br/>(e.g. CAFETERIA GATO AZUL)"]
    MEM{"Already in<br/>merchants?"}
    RULES{"Matches a rule?<br/>(own: rules.local and rules.web;<br/>Bizum: categorize/bizum.yaml;<br/>Spain: config/rules.yaml;<br/>elsewhere: categorize/paises/)"}
    EMB{"Similar (≥ 0.92)<br/>to a user/rule key?<br/>(if there are embeddings)"}
    CLEF["Model<br/>state: key + rounded average amount<br/>+ number of appearances + interval<br/>questions: category, flow_type, is_recurring"]
    CONF{"confidence ≥ 0.6<br/>and not Otros?"}
    ENR{"enrichment<br/>turned on?"}
    WEB["Web lookup<br/>→ summary + type of place<br/>→ the model again"]
    SAVE[("merchants + copied<br/>to transactions")]
    REV["Review queue<br/>(manual correction)"]

    KEY --> MEM
    MEM -- yes --> SAVE
    MEM -- no --> RULES
    RULES -- "yes · source=rule · conf 1.0" --> SAVE
    RULES -- no --> EMB
    EMB -- "yes · source=embedding" --> SAVE
    EMB -- no --> CLEF --> CONF
    CONF -- "yes · source=clef" --> SAVE
    CONF -- no --> ENR
    ENR -- no --> REV
    ENR -- yes --> WEB
    WEB -- "better · source=clef_web" --> SAVE
    WEB -- "not better" --> REV
    REV -- "source=user · conf 1.0" --> SAVE
```

## 3. Privacy boundaries: what leaves from where

Your transactions do not leave your computer. This diagram marks the three zones and what crosses each boundary.
If your model server belongs to someone else, they receive whatever crosses the first one.

```mermaid
flowchart LR
    subgraph local["Your computer"]
        direction TB
        RAW[("Excel, clean CSV, SQLite<br/>descriptions, amounts, balances, IBAN")]
        ANON["llm/anonymize.py<br/>rejects IBAN, 8+ digits,<br/>card-like groups, balances"]
        LOG1[("llm_calls<br/>model, purpose, tokens, hash")]
        LOG2[("web_calls<br/>provider, query, status")]
    end

    subgraph org["Your model server (optional: on your computer or someone else's)"]
        TXT["main model<br/>categories, assistant<br/>and second opinion"]
        EMB["embeddings<br/>(optional)"]
    end

    subgraph internet["Internet (optional, off by default)"]
        NOM["Nominatim (OSM)"]
        SX["SearXNG<br/>(yours)"]
        DDG["DuckDuckGo"]
        GP["Google Places<br/>(only with a key)"]
        MKT["Fund prices (FT, quefondos)<br/>and CPI (INE, Eurostat, ONS, BLS)"]
        NTFY["Phone notifications (ntfy or Gotify)<br/>only if you set the address"]
    end

    RAW -- "merchant keys +<br/>average amount rounded to tens<br/>+ number of appearances" --> ANON
    ANON --> TXT
    ANON --> EMB
    RAW -- "assistant: the question and the result<br/>of each query (totals by month,<br/>category or merchant; JSON ≤ 6k chars)" --> ANON
    TXT --> LOG1
    ANON -- "only the clean merchant key<br/>(no amounts, dates, people)" --> NOM
    ANON --> SX
    ANON --> DDG
    ANON --> GP
    RAW -- "ISIN or name of the confirmed fund;<br/>country code" --> MKT
    RAW -- "generic texts, no figures<br/>or merchants" --> NTFY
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

What **never** crosses any boundary: the IBAN, balances, dates of single transactions, and the original descriptions. Names that may be a person's are hidden
(`llm/tapados.py`): in direct debits, transfers and Bizum, any that does not look like a company; if the bank gives no kind of payment, those with a known first name.
The exact amount of a charge goes to the model when reviewing possible duplicates and, in *Ask*, when it is a merchant's only charge in the month: the total is that
amount. For less than 28 days it gets no merchants, and for less than 7, nothing. `MOOONEY_OFFLINE=1` blocks both boundaries at once, and the notices to your phone.

The public demo on GitHub Pages crosses none of these boundaries: `moooney snapshot` builds it in GitHub Actions from the made-up database of
`demo.py`, with only the versioned YAML files and no keys or model server in the environment. No data from this machine goes into it.

In *Settings*, with no address typed, *Test* looks for a server on the same computer (Ollama, Ollama seen from Docker, or LM Studio; `web/service.py`)
and checks that the chosen model can use tools and that Ollama lets it read enough text; if there is a decision model, that it answers like one. All currencies share this configuration.
When the server is on the same computer (`es_local`, in `llm/client.py`), it asks one question at a time and waits for the model to load.

## 4. Languages

The Spanish text in the code is the key of each translation. `idioma.py` picks the language (`MOOONEY_IDIOMA`, in *Settings*), reads the catalogue
`src/moooney/idiomas/<code>/LC_MESSAGES/moooney.po` and writes figures and dates with Babel. Templates use `_()` and `ngettext()`; `summary.js` has its
own `_()` with the sentences the page passes to it. Whatever a model reads is always written in Spanish (`escribe_en("es")`).

Every page is available in English. `test_idioma.py` renders them and fails if any text is left untranslated, also text written by the stylesheet
(`content:`).

**Command line.** The help of each command and option goes in `help=N_("…")`, not in the docstring, which the extractor does not see. `cli.py` translates
the whole tree at once when Typer builds it (`_traduce_ayuda`), after reading the language from `data/.env` if it is not in the environment.
`test_ordenes.py` fails if anything is left in Spanish.

**Categories.** A category is a Spanish key (`Alimentacion`) and never changes: it is like that in the database, rules, budgets, forms, URLs, exported
files and whatever a model reads. `nombre_categoria` (`categorize/taxonomy.py`), the `categoria` filter in templates, translates it where it is painted.
Words are not replaced in already written HTML: a shop can be called «Ocio». A category added by the user is shown as is. *Ask* gets the list of keys
with the name the user sees.

**Merchants.** Their names are not translated. The keys the app writes itself («Nómina», «Bizum enviado», «Transferencia a particular»…) are, and only
when shown: `legible`, in `nombres.py`. The search box of *Merchants* still searches by key.

**Demo.** In another language the amounts are the same and the made-up names change (`EN_INGLES`, in `demo.py`). `moooney snapshot` leaves Spanish in
`demo/` and each other language in its folder (`demo/en/`), with a link between the two copies of each page.

**Landing page.** The page at the root is `presentacion.html`, with the images from `docs/img`: English at the root and Spanish in `es/`. The addresses
the demo had when it lived at the root and in `en/` lead to the new ones (`mudanza.html`).

A model is always spoken to in Spanish and with figures like «1.234,56 €», which is how they are checked; only the answer is requested in the page's
language. Figures are reformatted after being checked (`a_castellano` and `al_idioma`, in `llm/ocultos.py`).

When you add or change a sentence, extract them all and translate the new ones (`msgstr ""`):

```bash
uv run pybabel extract -F babel.cfg --sort-by-file --no-wrap --add-location=file -o data/moooney.pot src/moooney
uv run pybabel update -i data/moooney.pot -d src/moooney/idiomas -D moooney --no-wrap --no-fuzzy-matching --ignore-obsolete
```

A new language starts the same way, with `pybabel init -l <code>` instead of `update`, and needs no code changes.

## 5. Modules and tables

```mermaid
flowchart TB
    subgraph cli["cli.py (typer)"]
        C1[inspect] --- C2[ingest] --- C3[status] --- C4[merchants] --- C5[categorize] --- C6[enrich] --- C7[review] --- C8[eval-modelo]
        C9[metrics] --- C10[recurring] --- C11[budget] --- C12[alerts] --- C13[web] --- C14[demo] --- C15[report] --- C16[watch] --- C17[backup] --- C18[reset] --- C19[ask]
        C20[dedupe] --- C21[snapshot] --- C22[export] --- C23[totp-secret]
    end

    subgraph src["src/moooney/"]
        BASE["root<br/>config · envfile · espacios · monedas · pais<br/>idioma · dinero · nombres<br/>automation · export · demo"]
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

    subgraph tablas["SQLite · data/moooney.db (one per currency)"]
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

    BK[("data/backups/<br/>database copies")]

    subgraph cfg["config/*.yaml"]
        Y1[settings]
        Y2[categories]
        Y3[rules · rules.local and rules.web ignored]
        Y4[llm]
        Y5[enrichment]
        Y6[budgets · ignored]
    end

    cli --> ING & CAT & ENRM & ANA & WEB & REP & CHAT
    WEB --> ING & CAT & ENRM & ANA & REP & CHAT
    REP --> ANA & LLM
    CHAT --> ANA & LLM
    CAT --> LLM
    ENRM --> LLM
    ING & CAT & ENRM & ANA & LLM --> DBM --> tablas
    DBM -- "watch once a day · before updating or deleting" --> BK
    Y1 --> ING
    Y2 & Y3 --> CAT
    Y4 --> LLM
    Y5 --> ENRM
    Y6 --> ANA

    classDef todo fill:#eee,stroke:#999,color:#666,stroke-dasharray: 4 3
```

## Glossary

Spanish words used in module, table, function and variable names.

| Spanish | Meaning |
|---|---|
| `apartar` (`aparta`) | set aside (removed transactions are kept apart) |
| `aviso` | alert, notice |
| `carga`, `cargar` | load |
| `cerrojo` | lock (file lock between processes) |
| `cifra` | figure, number shown to the user |
| `clave` | key, usually the merchant key; also an API key |
| `cobro` | charge, collection |
| `comercio` | merchant |
| `concepto` | the bank's description of a transaction |
| `copia` | backup copy |
| `cuenta` | account; also a calculation |
| `dinero` | money (amount formatting) |
| `escala`, `umbral` | scale, threshold (per currency) |
| `espacios` | "spaces": one separate set of accounts per currency |
| `esquema` | schema |
| `extracto` | bank statement |
| `fecha` | date |
| `fija` (`fijar`), `moneda_fija` | pin down; a database whose currency can no longer change |
| `flujo` | flow (`flow_type`: expense, income, transfer…) |
| `gasto` | expense, spending |
| `huella` | fingerprint of a transaction |
| `idioma`, `idiomas` | language, translations |
| `importe` | amount |
| `ingreso` | income |
| `leer` | read, parse |
| `letras` | letters (`letras_pdf`: words in a PDF and where they are) |
| `memoria` | memory, cache of calculations |
| `metas` | savings goals |
| `moneda`, `monedas` | currency, currencies |
| `movimiento` | transaction |
| `nombres` | names (how merchants are displayed) |
| `nota` | note written on a payment; also a score |
| `ocultos` | hidden (figures kept from the model) |
| `pais`, `paises` | country, countries |
| `perfil` | profile: how one bank's file is read |
| `previsión` | forecast |
| `principal` | main (the first currency) |
| `recibo` | direct debit, bill |
| `reglas` | rules |
| `saldo` | balance |
| `suelto` | single, on its own (one transaction) |
| `tarjeta` | card |
| `tema` | topic (of a Bizum note) |
| `traspaso` | transfer between your own accounts |
| `vigilancia` | folder watcher |

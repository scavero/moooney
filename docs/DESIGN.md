# moooney design

**English** · [Castellano](DISENO.md)

What each part decides and why. The diagrams are in [ARCHITECTURE.md](ARCHITECTURE.md) and how to use it, in the [guide](GUIDE.md).
Words in `code` are the Spanish names used in the source; see the [glossary](ARCHITECTURE.md#glossary).

## Principles

1. **Compute first, model second.** Reading statements, avoiding duplicates, adding up, forecasting and alerting are ordinary, tested code. A model
   only interprets merchant names nobody recognises and writes the answers of *Ask*.
2. **One figure, one value.** The same number is the same on every page because they all ask the same function for it. Amounts are rounded and
   written in one place (`dinero.py`).
3. **Data does not leave unless you decide so.** No server comes configured and web lookups are off.
4. **Repeating does no harm.** Importing the same statement twice duplicates nothing.
5. **What you correct wins.** Your correction holds forever and no model changes it.
6. **Better silent than invented.** If there is not enough data for a forecast or a score, the app says so and shows no number.

## Importing

- Everything is read through one door, `ingest/leer.py`. Santander and BBVA Excel files are recognised by their header, with the profiles in
  `config/settings.yaml`. OFX, CAMT.053, MT940 and Norma 43 already say what each field is. Anything else needs a learned profile.
- **A new bank is proposed and the person confirms it.** `ingest/perfil.py` infers columns, dates, decimals and sign by looking at the whole
  column, not cell by cell. Nothing enters the database before it is confirmed.
- **Each language, in one place.** Column names are in `ingest/columnas.py`; they also decide the file's encoding. A new bank is added with a
  made-up example in `tests/test_catalogo_bancos.py`.
- **The balance is the proof.** The starting balance of each transaction has to be the end balance of another one, in any order. If the bank only
  gives it at the end of the day, what lies between one balance and the next is added up. If more than half fail, the import is refused. Without a
  balance there is no proof, and the page says so and asks you to check whatever is not clear.
- **Reading is strict.** A cell that does not fit the profile is an error with its row, never an approximate figure. What the bank marks as pending
  or rejected is not loaded.
- **Each file remembers which profile read it** (`import_profiles`): reading it again or repairing it gives the same result even if the bank's
  profile changes.
- **One currency per database.** The first statement sets it (`meta.moneda`; without it, euros) and no other gets in: adding it as if it were the
  same would falsify every figure. Nothing is converted: another database is offered for it ([Several currencies](#several-currencies)). A symbol used
  by several currencies, such as «$», is asked about. If the file mixes currencies, one is chosen and you are told how many rows are left out. Alert
  thresholds are thought in euros and scaled to each currency (`monedas.py`). Fund prices are looked up in that currency.
- **One country per database** (`meta.pais`, in `pais.py`): it decides the inflation index and the merchant rules. Databases older than the setting
  have no row and belong to Spain. In a new one only what is certain is inferred: a euro or a dollar do not say the country, so it is asked.
- The bank description is rewritten to an internal form, with the operation first, which is Santander's (`ingest/banks.py` and
  `ingest/operaciones.py`). The rest of the app does not tell banks apart. With transfers this also matters for privacy: it is what separates the
  person's name from the key a model may see.
- **Undo** removes the transactions of an import and its file, and reads the other statements again in case any of them shared them.
- Santander's PDF («Extracto de cuentas personales») has its own reader and is checked balance by balance. If a single row does not add up, nothing is
  imported.
- **Other PDFs, with no template per bank.** `ingest/letras_pdf.py` gets each word with its place and `ingest/tabla_pdf.py` works out the table: the
  column names in `columnas.py` and where dates and amounts fall. The result is rows like those of an Excel file, which follow the same path. A line can
  get lost without anyone noticing, so the balance is stricter: a single mismatch blocks the import, and the only files that go in without asking are
  those in a format already confirmed, with their IBAN and every transaction checked. Whatever is left out is counted on the page. If the
  year is missing, the most recent one is suggested and nothing goes in until someone confirms it, file by file. What you owe on a card adds up just
  as well with the signs swapped, so it only counts as checked if the document shows a minimum payment and is read as a card, or never mentions credit cards. Limits on pages, letters,
  words and time keep a malicious PDF from hanging the app.
- **Duplicates.** In an account, a transaction is its account, date, amount and resulting balance. The description does not count, because the bank
  writes it differently depending on the report. The date may differ by a few days if amount and balance match. A card has no balance: account, date
  and amount count. The same when the same account arrives in a format with balance and another without. Equal keys are counted: if the file brings
  three and the database has two, one goes in.
- You are warned about suspicious overlaps and about gaps, which is when the balance of a row does not link with the next one.
- Deleting a transaction moves it to `transactions_removed`, so that it can be undone and so that it does not come back.

## Categories

Each merchant is decided once, not each transaction. `categorize/normalize.py` turns the bank description into a stable key: it removes terminal,
city, references and card. People's names are replaced by a four-letter code, an HMAC with a salt that only exists on your computer: each recipient
keeps their key without it being readable who they are.

The key goes down this cascade and stays where it fits: your correction, your rules, the general rules, similarity to another known key (if there is
an embeddings model) and, last, the model. With low confidence or «Otros» (other), it goes to the review queue. The list of categories is closed
(`config/categories.yaml`) and their descriptions are what the model is told.

**Rules per country.** Spain uses only `config/rules.yaml` (and `bizum.yaml`, which applies to everyone), without the common pack: so no category
changes for people who were already there. The others load `categorize/paises/comun.yaml` (international brands and bank operations) and their
country's file, if there is one. A pack only carries brands that leave no doubt: an ordinary word or a name that sells everything gets no rule,
because a gap gets reviewed and a mistake goes unseen.

Names are stored in capitals without accents, as the bank writes them. Proper accents and capitals are added when shown (`nombres.py`,
`taxonomy.py`), so they do not affect comparisons.

### Bizum: what the note says

(Bizum is Spain's phone-to-phone payment.) Almost every Bizum received pays back a shared expense. Counting it as income inflated both what comes in
and what is spent on dinners or petrol.

- **The topic goes into the key, the note does not.** `normalize.py` looks in the note for whole words from a closed list and adds the topic:
  `BIZUM RECIBIDO RESTAURANTES`. Nothing of the free text or the name stays in the key, so none of it reaches a model either.
- **When in doubt, no topic.** Words with several meanings («casa», «gas», «coche»), notes with two topics and those that may be either income or
  something shared («clases de pádel») are left out. The dinner on a trip belongs to the trip.
- **What is shared is `expense` with a positive amount**, like a shop refund: it subtracts from its category and savings do not change. *Transferencias*
  (transfers) can end up negative. The forecast does not repeat a shop refund, but it does repeat Bizum, if they are the norm of recent months (the
  median).
- **The rules are in `categorize/bizum.yaml`**, inside the package, and not in `config/rules.yaml`: whoever has their own copy would not have
  received them. Your own rules come first.
- **On update**, those that gain a topic are decided again even if the old key had been corrected by hand: back then they could not be told apart.
  Those still without a topic keep that correction.

**A single transaction.** A Bizum or a transfer does not always mean the same, so the category of one transaction can differ from its merchant's. It
is saved in `overrides` by its fingerprint, and the database applies it with triggers, like the flow: it holds after importing again, recomputing keys
or categorising again without every statement having to remember it. "With the same note" also gives it to the Bizum yet to arrive.

### Flow type

Each transaction has a `flow_type`, which decides how it counts:

| Type | Example | How it counts |
|---|---|---|
| `expense` | supermarket, electricity bill | Spending. Refunds subtract |
| `income` | salary | Income |
| `transfer_internal` | transfer between your own accounts | Does not count |
| `investment` | contribution to a fund | Savings, not spending |
| `card_settlement` | monthly card charge | Spending, unless you have imported that card's purchases |

While a transaction has no category, it counts by its sign: `income` if it enters an account, `expense` if it leaves or belongs to a card. The
database itself sets it (triggers in `db/schema.sql`), whichever way it got in.

Then `repo.flujos_sin_categoria` sets aside what the other transactions make clear is neither spending nor income: the same amount leaving one account
and entering another within three days (transfer) and what enters a card without being from a merchant where you have bought (its payment).
«DEVOLUCION X» (refund of X) subtracts from spending if there are purchases at X.

## Calculations

- **Current month and complete months.** Averages and comparisons use only complete months. What belongs to today (balance, forecast) is not mixed
  with a past month. Functions receive the date (`as_of`), so a past day can be reproduced.
- **Recurring.** A merchant is recurring if its charges follow a recognisable period. The amount may vary. The calendar, fixed costs and price-rise
  alerts come from this.
- **End of month.** What is already spent and received, plus the recurring items still to come, plus the normal variable spending of the remaining days.
- **Coming months.** Three simple methods compete at predicting months already known, and the one that errs least wins. The range comes from those
  errors and promises to be right 8 times out of 10; a test checks it with made-up series.
- **Budgets.** The proposal is the median of the last complete months, with a cut in variable spending.
- **Alerts.** Each one is a rule that can be explained in one sentence. They carry a key so as not to repeat.
- **Goals.** They start from the recent average month and separate fixed from variable, so as not to count the same cut twice.
- **Texts.** The sentences with figures in Overview, Trends and Report are written by the app. A model can miscopy a number or draw a wrong
  conclusion, and here it is not worth it.

### Estimated solvency

It is moooney's own 0 to 100 score on habits, not a bank's. It weighs the savings rate (25), the cushion in months of spending (25), income stability
(20), months without going negative (20) and the load of fixed costs (10). Debt only counts if you declare that all your debts are paid from imported
accounts: without that, the score would reward not having shown a loan.

A cushion of less than a month or a recent overdraft cap the score, because good savings do not make up for them. The thresholds are internal
references and are all together in `analytics/score.py`. With fewer than three complete months there is no score.

### Investments

The statement says how much you put in, not what it is worth. Units are estimated by dividing each contribution by the price on its day, and you can
correct the value with the one your bank gives. The bar to beat is inflation: each contribution, updated from its month. This way, putting in more
does not look like a return.

The inflation index is the one of the database's country and is only used if its prices are in the accounts' currency. When updating, the whole series
is replaced, because statistics offices rebase and mixing two would give a false inflation. If a month is missing in the middle (the United States did
not publish October 2025), the rise between its neighbours is split evenly and the page says so. Eurostat is read from `prc_hicp_minr`:
`prc_hicp_midx` ends in December 2025.

## Models

The app talks to any server compatible with the OpenAI API and ships with none set. Everything goes through `llm/client.py`, which retries, records
each call in `llm_calls` and adapts to servers that reject `max_tokens`, `response_format` or `temperature`.

When classifying in a batch, a model that fails several times in a row stops being asked (`LLMClient.racha`): once is enough if it rejects the key or if, on
the same computer, the wait runs out; three times if the server does not respond; eight if its answers are no use. What is classified is kept and the reason is shown on screen.
What the server says when it rejects a request only goes to the program's log, without anything that looks like what was sent or the key.

There are four roles (`redaccion`, `embeddings`, `sugerencias` and `clef`: writing, embeddings, suggestions, decisions) and only the first is needed.
They are chosen in *Settings* or in `config/llm.yaml`. If you change the address to another server, the stored key is deleted: that way it is not sent
to someone it does not belong to.

**What a model receives.** To categorise: the clean key, the type of operation, the rounded average amount and how often it appears. For possible
duplicates: also the exact amount and the days apart. In *Ask*: your question and totals by month, category or merchant. `llm/anonymize.py` cuts any
text shaped like an IBAN, card or long reference.

**What it does not see.** The original description, your account, recognised people's names and your balance. In *Ask*, the balance, the value of
investments and projections travel as a placeholder (`{{nombre}}`) that the app fills in when showing the answer (`llm/ocultos.py`).

**Decision models.** With a chat model, `ChatJsonDecider` asks for JSON with a schema. A model like
[Clef-Flash](https://huggingface.co/Cloudflare/clef-flash) does not chat: it receives a single user message with this JSON as text and answers with
another.

```json
{"state": "Clave: LIBRERIA INVENTADA. Tipo: compra con tarjeta. Importe medio: 20 EUR. Apariciones: 3.",
 "questions": {"category": {"type": "choice", "criteria": {"Compras": "ropa, libros, tecnología", "Otros": "no se sabe"}}}}
```

```json
{"answers": {"category": {"choice": "Compras", "confidence": 0.91}}}
```

`moooney eval-modelo` measures the accuracy of the one you use against hand-labelled merchants.

## Web lookups

They are optional and recorded in `web_calls`. For a doubtful merchant only its clean name is searched (OpenStreetMap, your own SearXNG, DuckDuckGo
or Google Places) and the result is used to ask the model again. For investments, the price of the funds you confirm and the country's inflation index
are queried (INE, Eurostat, ONS or BLS), for which only the country code leaves. Amounts and transaction dates never leave.

## Web

- FastAPI, Jinja and HTMX, with no build step. Libraries and fonts are served from the repository.
- **Calculation memory** (`db/memoria.py`). While the database does not change, the same question gives the same answer and the work is not repeated.
  It expires when the database changes (also from another process), the day, or the settings that go into the accounts.
- Static files carry `?v=` with their content, so the browser caches them without ever keeping an old one.
- **One database, several processes.** SQLite in WAL mode and a file lock: the web and the watcher do not import at the same time.
- **Security.** It listens on `127.0.0.1`. Without a user and password it only answers by IP or `localhost`. It rejects forms from another origin, and
  the content policy prevents loading or sending anything outside. What a model writes is shown as text.

### Updating

- **The database carries its version** (`PRAGMA user_version`, `ESQUEMA` in `db/repo.py`). If it is older, it is copied and then changed; if it cannot
  be copied, it is not opened. If it is newer, neither: the old program does not know what is inside. The same before recomputing merchant names.
- **Each published version leaves a made-up database** in `tests/bases/`, with the figures it gave. `test_actualizar.py` opens them all and requires
  the same figures, to the cent, and the same rows.

### First run

- **One screen, no steps**: language, first statement and where the data is kept. The demo is a link. If you arrive from another computer and there is
  no password, it tells you how to set one; it looks at the requested address, because inside a container the web always listens on all.
- **The browser's language** is only proposed on an unused installation with no language chosen. It is saved when you do something in it. Whoever was
  already using it, or has deleted their data to start over, notices nothing.

### Several currencies

- **Another database, not another column** (`espacios.py`). With the currency as data in each row, a query that forgot to filter it would add two. In
  separate files that cannot happen, and no query changes. The original database does not move.
- **The currency goes in each request**, not in the server: two tabs can see two. The page says which one it is (`X-Moneda`), and the cookie only
  decides on entry. Asking for one that does not exist gives a 404, never another one. The calculation memory was already per file.
- **It is opened by hand and with a statement in front.** The file waits unloaded until you confirm. From then on each database has its own noted
  down (`meta.moneda_fija`): emptying it or restoring a copy does not change it, and a copy in another currency is rejected.
- **With no currency written and several open**, it is asked, unless the account is already known.
- **One job at a time and a single lock** for all. A job records its accounts from the start, so switching currency does not divert it, and its log is
  only seen in them.
- **Corrected merchants are not shared.** A merchant can appear in two currencies, but copying it would require syncing databases. Rules, which are
  files, do apply to all.

### Language

- **One per installation**: it applies to the page, jobs and saved alerts alike, without passing the language from function to function.
- **Spanish is the key.** An untranslated sentence comes out in Spanish, never as a code. With Spanish set, nothing else is loaded.
- **Categories do not change in the database**: they are data, and rules and budgets name them.
- **The catalogue is read from the `.po`**, without compiling it first: one step less for whoever translates.

## Left out on purpose

- **Direct bank connection.** It requires being or hiring a regulated aggregator and a third party seeing your transactions.
- **Several users and synchronisation.** It is an app for one person and one computer.
- **Complex statistical models.** With two or three years of monthly data they would learn noise and could not be explained.

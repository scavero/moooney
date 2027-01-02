# User guide

**English** · [Castellano](GUIA.md)

What you need to use moooney with your own data. To try it with made-up data, the [README](../README.md) is enough.

[Your data](#your-data) | [Models](#models) | [The pages](#the-pages) | [Privacy](#privacy) | [Docker](#docker) | [Updating](#updating) |
[Scheduling](#scheduling-on-windows) | [Connections](#optional-automation-and-connections) | [CLI](#cli) | [Settings files](#settings-files)

## Your data

1. **Export** the transactions of your account from your bank's website. Then upload them on the
   *Import* page (drag them or choose them) or put them in `data/excel/`. Santander and BBVA are Spanish banks;
   the menu names below are the Spanish ones you will see on their websites:
   - **Santander**: Cuentas → Movimientos → a wide date filter → Descargar → Excel.
   - **Santander, old dates**: the PDF «Extracto de cuentas personales», with text you can select. It is checked
     balance by balance: if something does not add up, nothing is imported.
   - **BBVA**: Cuentas → Movimientos → Exportar → Excel («Últimos movimientos»).
   - **Santander credit card**: its transactions in Excel, in either of its two formats
     (`.xlsx` with «Divisa» or `.xls` with «Importe EUR»). You do not need the debit card: it is already in the account.
     Purchases count one by one, and the monthly card payment from the account stops counting as spending
     in the months it covers, so nothing is counted twice.

   - **Any other bank**: Excel, CSV, Norma 43 (the Spanish bank file format: `.n43`, `.q43`, `.aeb`), OFX, QIF, MT940 (`.sta`, `.940`) or CAMT.053 (`.xml`), one account per file. If you can choose, pick one that
     has the balance after each transaction: it proves that everything was read well. The first time,
     *Am I reading it right?* opens with the transactions already read. Compare them with your bank, change what is wrong and
     import them. The next statement from that bank is recognised.
   - **A PDF from any bank**, if you can select its text. Use it when there is no Excel or CSV: a PDF has no real columns, so moooney works
     them out. You check the first one like any other file; later ones go in on their own only if they show the IBAN and the balances add up to the cent.
     If they do not add up, it cannot be imported; if there are no balances, moooney says so and you check it. If the PDF does not say
     which year it is from, moooney asks. Scanned PDFs, PDFs with a password and PDFs with several accounts are not read.
   - **Currency**: your first statement sets it. If the bank only writes «$», moooney asks which one it is. A statement in another
     currency, moooney offers to keep it apart: see [Several currencies](#several-currencies).
   - **If you make a mistake**, *Undo* in the *History* on the *Import* page removes that whole statement.

   The bank is recognised by the header of the file, so you can mix banks in the same folder. Statements may
   overlap: a transaction that is already there is not added again. Import warns you
   if there are repeats or if the balances do not add up.
2. **Models (optional)**: point moooney to your model server as explained in
   [Models](#models). It also works without models: it categorises with rules and memory, and the report comes from
   plain calculations.
3. **Your own rules (optional)**: copy `config/rules.local.example.yaml` to `config/rules.local.yaml` and add
   the shops near you or the services you pay for. That file stays out of git and wins over the general
   rules.
4. **Start** the web app and upload your first statement:

```powershell
uv run moooney web
```

   The first time, the *Start with a bank statement* screen asks only for that, in your browser's language (or lets you look at a
   demo first). Uploading it imports it, categorises it and recalculates recurring charges and alerts. What is still unclear you
   check in *Merchants*; the other buttons are in *Import → Advanced*.

5. **Every month**: export the new month and upload it on *Import*: it is imported and categorised at once. You can
   also leave it in `data/excel/` and press *Import*. Nothing is duplicated. If you would rather
   forget about it, `uv run moooney watch` watches the folder and does all the work by itself (or use a scheduled task, below).

## Models

They are optional. They give a category to merchants moooney does not know, and they power *Ask*. Any
server compatible with the OpenAI API works, and none is set up by default.

1. Install [Ollama](https://ollama.com) and download a model that fits the memory of your graphics card, or the unified memory of a Mac:

   | Memory | Model | Size |
   |---|---|---|
   | 8 GB | `ollama pull qwen3.5:4b` | 3.3 GB |
   | 12 GB | `ollama pull qwen3.5:9b` | 6.6 GB |
   | 24 GB | `ollama pull qwen3.5:27b` | 17 GB |

2. In Ollama's settings, raise **Context length** to 16k (or start it with `OLLAMA_CONTEXT_LENGTH=16384`). With less than 24 GB
   it comes with [4k](https://docs.ollama.com/context-length), which is not enough for *Ask*.
3. In moooney's *Settings*, press **Test connection** with the address empty: it looks for Ollama or LM Studio on your computer and
   shows the models you have. Choose one, test again and *Save*.

The test does not only check the connection: it gives the model a made-up query and says whether it will work for *Ask*. Any other
model that can use tools and takes at most about three quarters of the memory will do. The ones in the table were chosen for their
size and for that; we have not measured which one is right more often. To measure yours with your own merchants, run `moooney eval-modelo`.

| Server | Address |
|---|---|
| [Ollama](https://ollama.com), on your computer | `http://localhost:11434/v1` |
| Ollama, with moooney in Docker | `http://host.docker.internal:11434/v1` |
| [LM Studio](https://lmstudio.ai), on your computer | `http://localhost:1234/v1` |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`), on your computer | `http://localhost:8080/v1` |
| A paid service | The one it gives you, usually ending in `/v1` |

**Who gets what.** With a model on your computer nothing leaves it. With a third-party service, that service receives what is
explained in [Privacy](#privacy).

Under *More models, optional* you can add three more:

| Model | What for | If missing |
|---|---|---|
| Similar names (embeddings) | Recognising variants of a merchant's name | The main model is asked |
| Suggestions | Finishing your sentences in *Ask*. Better a small, fast one | You get fixed suggestions |
| Decision | Choosing the category with a [Clef-Flash](https://huggingface.co/Cloudflare/clef-flash) type model. A chat model won't do here: *Test connection* checks it | The main model does it |

**Without the web app.** You can set the same things with environment variables, in `data/.env` or in a `.env` copied from
[`.env.example`](../.env.example). The environment wins, then `data/.env` (where *Settings* saves), then `.env` and
last `config/llm.yaml`. The variables are called `LITELLM_*` for compatibility and work with any server.

moooney asks Ollama models that think before they answer not to do it. With another server, if the model leaves empty replies, look at
`chat_extra` in `config/llm.yaml`. When classifying, each answer is limited to 4,000 tokens: enough for some short thinking, and one that
never ends is cut off and you are told.

If the server is on your computer, moooney asks one question at a time and waits up to 5 minutes for each answer, so the model has time to
load. If it is elsewhere, it asks up to 8 at once and waits 30 seconds. To change that, set `timeout_s` and `max_concurrency` in
`config/llm.yaml`: what you write wins. A copy from 2.8.0 or earlier already had a 30 and an 8 written in it, and those count as not chosen;
if you really want them, delete the `backoff_s` line.

## The pages

The web app has five sections, with *Data* apart; pages that share a section are tabs inside it:
**Overview** (and *Alerts*, with recurring charges), **Transactions**, **Trends**, **Plan** (budgets and goals, on the same
page), **Ask** (and *Monthly report*) and **Data** (*Import*, *Merchants* and *Settings*). Categories are saved in the database with their Spanish
names and shown in your language.

- **Overview**: it opens with one figure and a **verdict in one sentence**, worked out without any model. During the
  month the figure is the month-end forecast (“you’re on track to save €396 this month”); once the month is over,
  what you saved. Below, **your balance** (all accounts added up) day by day and its 30-day forecast, with
  the income and bills still to come and the lowest point; income, spending and money set aside; and the **money flow**,
  which links where money comes from with where it goes. When you choose a category, the charts on the page stick to it.
  Then a single **To check** list: alerts you have not seen, merchants to check and serious findings
  (a small cushion, months in the red, a category already above a normal month). And, folded, *This month’s pace*.
  If more than a quarter of the money in the period has no category, it says so below the figure:
  until then it counts by its sign, and a Bizum or a transfer you received can inflate your savings.
- **Trends**: month-end forecast, cushion in months and *What’s changing* in each category (trend,
  step changes, odd months and how much is regular spending), with the last two years drawn, the forecast and its
  range. Also the estimated financial health, *Where it has gone* and the month-by-month table.
- **Investments** (inside Trends): what your funds and pension plans are worth against your country's inflation (CPI), month by month, and separate
  savings (another account or cash, which does not grow), with a compound interest projection (you choose the return).
- **Quarter, year or range** (period selector on the Overview): the totals of the period against the previous
  equivalent one (cut at the same point if it is not over): income, spending, savings, each category with its
  difference, spending month by month and the most and least expensive months.
- **Transactions**: filter by period (month, quarter, year or a date range), category, flow, account and text, with totals
  for the filter; you fix a category on its own row, for the whole merchant. To change **just one transaction**, open it with «···» and choose
  under *Just this one*; for a Bizum you can tick that it applies to all those with the same note. **Export CSV** downloads the whole filter ready
  for Excel. With several banks, the balance on the overview is the sum of the last balance of each account.
- **Bizum** is the Spanish way of sending money from phone to phone. Each one counts by what its note says. If someone pays you back for a
  «cena» (dinner), it comes off *eating out*; if you pay for «gasolina» (petrol), it adds to *Transport*; if you are paid for some «clases»
  (lessons), it is income. Without a clear note, money you receive is taken as a shared expense being paid back and comes off spending, under
  *Transfers*. Your savings for the month are the same either way. If almost all you receive is income, give «Bizum received» the *Income*
  category in *Merchants*.
- **Merchants**: the page is a **review queue**. Each unclear or uncategorised merchant (the ones that matter come first: two or more
  transactions, or €30 or more; among them, from most to least money) is shown large with its evidence (the last transactions, the current category
  with its confidence and what the web says), three suggestions with a key each (1-3), Enter to confirm and S to
  skip. A correction applies to all the merchant's transactions for good. **Without a model**, this is how you categorise
  everything; meanwhile, money out counts as spending and money in as income. The full table of
  merchants, with source, confidence and filters, is folded below. Before checking by hand, *Import → Advanced* offers
  **Retry unclear ones** (asks the model again with the type of transaction and the web summary) and
  **Second opinion** (the text model reviews them in batches and only changes one if it is sure). In **Your rules**
  you make a rule without editing files (“starts with” / “contains” → category), with a preview of what it affects.
- **Recurring** (on the *Alerts* page): it opens with **What has gone up** (subscriptions that changed price and bills that are
  rising, with their yearly cost) and continues with the calendar of charges for the next 30 days.
- **Plan · budgets** (proposed from the median of 6 months, editable in place, tracked with a projection).
- **Plan · goals** (same page, folded until you use it): how much you want to put together and by when, when you get there at your
  pace and a *what if* simulator that trims categories or cancels recurring charges.
- **Alerts** (budget at 80 / 100 %, unusual amount, duplicate charge, new recurring charge, price
  rise, rising bill, income that does not arrive, projected negative balance, fees).
- **Monthly report**: how the month went, where the money goes and what to cut, by impact. The app writes it, with no
  model, and always with current data.
- **Ask**: an assistant you can ask about your spending or for advice. The figures come from
  plain queries over your totals (never single transactions) and the text model writes the
  sentences; each answer says what it looked up.
- **Import**: drag your statement in and that is all: it is imported, categorised and the alerts recalculated.
  The page only tells you about what needs action (statements not imported, transactions without a category, unclear
  merchants) and keeps the other buttons under *Advanced* (categorise again, online lookups, backups,
  deletion). History of imports and jobs.
- **Settings**: the model server (and the Google Places key, optional) without editing files, with a connection
  test, the offline mode switch and *What has left this computer*, the log of what went to models and the internet. Keys are never shown in full.
  Also language, country and the card limit.

## Language

In *Settings*, *Language*: Spanish or English. A new installation starts in your browser's language, if it is one of the two. Pages, figures,
dates and category names change, and *Ask* answers in that language. Categories you add yourself are shown as you write them. In the files you
download (CSV, QIF) categories are always in Spanish, so that other programs still recognise them if you change language. Your choice applies to
the whole installation; you can also set it with `MOOONEY_IDIOMA=en`. The command line
follows the same choice; the names of commands and options do not change.

## Country

In *Settings*, *Country*: it decides which inflation your investments are compared with and which merchants are recognised without a model.
People who already used moooney stay in Spain. In a new installation your first statement sets it if it leaves no doubt (it is from Santander or
BBVA, or in Norma 43, or its currency belongs to one country only); if it does leave doubt, moooney asks. Changing it goes over the categories you
have not set yourself again.

- **Inflation**: Spain (INE), the other EU countries, Iceland, Norway and Switzerland (Eurostat), the United Kingdom (ONS) and the United States
  (BLS, last 20 years). If your accounts are in a currency other than the country's, there is no comparison, and the page says so.
- **Merchants**: there are rules for Spain, the United Kingdom, Ireland, France, Germany, Italy, Portugal and the United States. Elsewhere only
  international brands are recognised; you or the model decide the rest.
- **Fund prices**: they are looked up in the currency of your accounts. United States funds are usually not found: type the value yourself.

## Several currencies

Each currency has its own accounts: they are never added up or converted. When you upload on *Import* a statement in another one, moooney tells
you and waits until you press *Open accounts in …*. From then on there is a small selector in the menu, and the whole app shows only the one you
choose. Later statements go to their own by themselves. With one currency you will see none of this.

- **Kept per currency**: statements, transactions, categories you correct, budgets, goals, investments, alerts, conversations, declared debt,
  country, inflation, bank formats you teach and backups. Undo, deleting the data and restoring only touch the one you are looking at.
- **Shared**: password, language, models and merchant rules, yours too.
- **Where they are**: the first ones stay in `data/moooney.db`; the others are in `data/monedas/USD/`, with their own database, `excel/`,
  `backups/` and `budgets.yaml`. To take everything with you, copy the whole `data` folder, not just the first database.
- **Watcher**: `moooney watch` looks at the folder of each currency. A statement in another currency that is already open, dropped in
  `data/excel/`, is moved to its own. If it is not open, it is not imported, and it says so.
- **Terminal**: `moooney --moneda USD status`, and the same with any command. Without `--moneda`, the first ones.
- **Outside the web app**: `/api/summary?moneda=USD`. Without it, the first ones. With several, the answer includes `moneda`.

## Privacy

- `data/`, `reports/`, `config/budgets.yaml` and `.env` are ignored by git and left out of the Docker image.
  A key saved from *Settings* lives in `data/.env`, readable only by your user on Linux.
- Models receive clean merchant names (no IBANs, balances or references) with their rounded
  average amount, charges that may be repeated and, in *Ask*, what you type and totals. A barrier (`llm/anonymize.py`) rejects any text that looks like an IBAN, a card or
  a long reference before it is sent. The balance of your accounts and separate savings, what your investments
  are worth and have earned, and the projections that come from them are filled into the answer by the app: the model only sees a gap.
  What you put into investments each month, and whether you are up or down, does reach it. Everything is logged in `llm_calls` and `web_calls`, visible in *Settings*.
- In direct debits, transfers and Bizum, any name that does not look like a company goes as “NOMBRE OCULTO ABCD” (hidden name), and the app
  puts it back in the answer. If your bank does not say what kind of payment it is, only names with a known first name are hidden.
- To compare your investments with inflation, moooney asks Financial Times, quefondos.com and the statistics office that applies (INE in
  Spain, Eurostat, ONS in the UK or BLS in the US): only the fund name or code is sent, when you press “Find out what the investments are” or have
  confirmed them, and your country. Never amounts or dates.
- What a model writes is shown without links, images or HTML, and the browser only lets the pages load
  from and send data to your moooney.
- The web app only listens on `127.0.0.1` by default. If you open it to your network (`--host 0.0.0.0`, Docker, a proxy),
  set `MOOONEY_USER` and `MOOONEY_PASSWORD` in the environment or in `data/.env` and restart: the whole app will ask for a username
  and password (sessions last 30 days; changing the password or the second factor ends them all). Without those two variables it asks for nothing. If the login is only half set up
  (just one of the two, for instance), moooney does not start and says what is missing. Neither does `moooney web --host 0.0.0.0` without a password, unless you add `--sin-clave`.
  `/health` answers without a session, so you can check that it is alive. It is a single user, not an account system;
  if an agent or a script has to get in, give it its own login with `MOOONEY_AGENT_USER` and `MOOONEY_AGENT_PASSWORD`
  (it can do all you can; remove it by deleting those two variables and restarting).
  Without a username and password the app only answers to an IP address or `localhost`; to reach it by a domain name,
  add it to `MOOONEY_ALLOWED_HOSTS` (comma separated) or, better, set a username and password.
  After 5 failed logins in 15 minutes from one IP (one network, with IPv6) you have to wait. With a proxy in front, put its address in
  `MOOONEY_TRUSTED_PROXIES`: without it moooney sees everyone at the proxy's address, and one person's failures make the rest wait. You do not need it if
  the proxy is on the same computer, outside Docker. Signing out ends that session, even if someone copied the cookie. To end them all, delete the
  `MOOONEY_SESSION_SECRET` line from `data/.env` and restart.
- `MOOONEY_OFFLINE=1` (or `true`) blocks every call to models and the internet, phone alerts included; everything else keeps working.
- The web libraries and fonts (htmx, Chart.js, Fraunces, Work Sans and the DejaVu Sans symbols) are served from the repository itself:
  the web app makes no outside requests.

## Docker

### With the published image

The one in the [README](../README.md#get-started): you save [compose.yml](compose.yml) and run `docker compose up -d`, with
nothing to clone or build. Then open http://127.0.0.1:8765 and upload your statements on the *Import* page. Your data, settings
and reports are not in a folder of yours but in a Docker volume (`datos`): `docker compose down` keeps it and
`docker compose down -v` deletes it. Variables such as `MOOONEY_USER` go under `environment:` in that file. It does not watch
a folder for new statements.

### From a clone

In the repository folder:

```powershell
docker compose up -d
```

The first time it builds the image. Then open http://127.0.0.1:8765 and set up models in *Settings*, or
copy `.env.example` to `.env` before starting. `./data`, `./config` and `./reports` are mounted as volumes:
the image holds no data. moooney runs with uid 1000, so those three folders must be writable by it. On Linux, if `id -u` says
another number, the simplest is the published image. To have the work run by itself when you drop a new statement in `data/excel/`:

```powershell
docker compose --profile watch up -d
```

The port is only published on `127.0.0.1`. If you serve it to other machines, set a username and password first
([Privacy](#privacy)): without them, anyone who reaches the app can see your transactions.

**On a home server.** There is a template for [CasaOS and ZimaOS](catalogos/casaos.yml) (*App Store → Custom install → Import*) and another
for [Unraid](catalogos/unraid.xml) (copy it to `/boot/config/plugins/dockerMan/templates-user/`), and a YAML file for
[TrueNAS](catalogos/truenas.yml) (*Apps → Discover Apps → ⋮ → Install via YAML*). All three ask for a password, because there the
page can be seen from the whole network. They use the published image. They are not in those app stores and have not
been tried on those systems: only with Docker and the same options.

## Updating

From a clone, `git pull` (and `docker compose up -d --build` if you use Docker). With uv without cloning, the usual
command, `uvx --managed-python --from https://github.com/scavero/moooney/archive/refs/heads/main.zip moooney web`,
checks for a new version every time and downloads it by itself. Without the Internet it fails: `uvx --offline
--managed-python --from …` (the rest the same) starts the last one you downloaded. With the published image
([compose.yml](compose.yml)), `docker compose pull` and `docker compose up -d`. Your database is brought up to date when
moooney starts. A backup is saved in `data/backups/` before anything is changed, and the exact place is shown in the log
and in *Import → Advanced → Backups*. To go back to it, `moooney backup --restore <file>`. A database already opened by
a newer version does not open with an older one: it says so and touches nothing (from the first version after 2.7.0;
earlier ones do not check).

## Scheduling on Windows

Instead of leaving `watch` running, a scheduled task that runs `moooney watch --once` every day at 9
imports whatever is new in `data/excel/`, categorises, looks merchants up (if turned on) and recalculates alerts.
From PowerShell, in the repository folder:

```powershell
$uv = (Get-Command uv).Source
schtasks /Create /TN "moooney" /SC DAILY /ST 09:00 /F /TR "`"$uv`" run --directory `"$PWD`" moooney watch --once"
```

`schtasks /Run /TN moooney` runs it by hand and `schtasks /Delete /TN moooney /F` removes it. On Linux or macOS,
the same with a `cron` line: `0 9 * * * cd /path/to/moooney && uv run moooney watch --once`.

## Optional automation and connections

Everything is off by default. Turn it on with variables in the environment or in `data/.env`, then restart the web app and the watcher.

| Variable | What it does |
|---|---|
| `MOOONEY_NTFY_URL` | Phone notifications with [ntfy](https://ntfy.sh) (`https://ntfy.your-domain/topic`) or Gotify (`https://gotify…/message?token=…`): new alerts, watcher or backup failures, reminder to export. Only generic text, no figures or merchants. In Spanish: the title is «name · Finanzas: what happened», with an ntfy priority and the tag `finanzas`. |
| `MOOONEY_EQUIPO` | Name of the machine in the notification title (`moooney` by default). |
| `MOOONEY_REMIND_DAYS` | Days without new data before you are reminded to export a statement (35). Also shown on the Overview. |
| `MOOONEY_AUTO_RETRY=1` | Once a day, the watcher categorises the pending merchants again. |
| `MOOONEY_OFFSITE_DIR` + `MOOONEY_BACKUP_KEY` | The daily backup is also saved encrypted (AES, key derived from your passphrase) in that folder: a USB disk or a mounted network folder. It is checked by decrypting it. To go back: `moooney backup --decrypt file.enc` and then `--restore`. |
| `MOOONEY_TOTP_SECRET` | Second factor at login. Make the secret with `moooney totp-secret` and add it to Aegis or Google Authenticator. |
| `MOOONEY_AUTH_HEADER` + `MOOONEY_TRUSTED_PROXIES` | Login handled by Authelia or Authentik: the app accepts the user in that header (e.g. `Remote-User`) only if the request comes from those IPs or networks (the proxy's). With `MOOONEY_USER` set, only that user gets in; without it, anyone the proxy lets through. |
| `MOOONEY_TRUSTED_PROXIES` | Address or network of the proxy, comma separated. On its own too: it is who moooney believes about the visitor's IP (`X-Forwarded-For`) when it counts failed logins. |
| `MOOONEY_API_TOKEN` | `GET /api/summary` with `Authorization: Bearer …` gives the month's totals (no transactions, merchants or balance), for Home Assistant or another dashboard. |

Home Assistant sensor (`configuration.yaml`). The field names in the answer are in Spanish (`gastos` is spending,
`avisos_pendientes` is unread alerts):

```yaml
rest:
  - resource: https://moooney.your-domain/api/summary
    headers: {Authorization: !secret moooney_token}
    scan_interval: 3600
    sensor:
      - {name: "Monthly spending", value_template: "{{ value_json.gastos }}", unit_of_measurement: "€"}
      - {name: "moooney alerts", value_template: "{{ value_json.avisos_pendientes }}"}
```

**On your phone:** open the app in Chrome or Edge and choose “Install” or “Add to Home screen”. On Android, from your
bank's app, “Share” the statement with moooney to upload and import it, in any of the formats that Import reads.
This is an Android thing: Safari on iPhone does not let a web app receive files.

**Synced folder:** the watcher imports everything that appears in `data/excel`. If you sync it with
Syncthing (or share it over SMB) with the downloads folder of your laptop or phone, exporting the
statement is enough: a few minutes later it is imported. With Docker from a clone, mount that synced folder on `./data/excel`.

**Actual Budget and Firefly III:** on Transactions, «QIF» and «OFX» export the current filter for Actual (the OFX has
an id per transaction: importing it again does not duplicate). For Firefly III, export the CSV and load into its Data
Importer the configuration from `/transactions/firefly-importer.json`, which maps every column.

**Calendar:** on *Alerts*, *Calendar (.ics)* downloads the charges and income expected in the next three months.

## CLI

Almost everything in the web app, from a terminal. `uv run moooney --help` lists the commands. With
[several currencies](#several-currencies), `--moneda USD` goes before the command. Help and output come in your language;
some names of commands and options are Spanish words:

| Command | What it does |
|---|---|
| `inspect FILE` | Checks that a statement is understood (structure only, never values) |
| `ingest` | Imports the new statements in `data/excel/` (running it again does not duplicate) |
| `status [--json]` | State of the database; optional JSON for scripts |
| `merchants` | Merchants with number of transactions and amount |
| `categorize` | Categorises in steps; `--refresh-rules`, `--rebuild-keys`, `--enrich`, `--retry-dudosas`, `--second-opinion`, `--no-llm`, `--dry-run` |
| `enrich` | Online lookups; `--dry-run --out file` lists the queries without sending anything |
| `review` | Fix unclear and *Other* merchants by hand |
| `eval-modelo` | Measures the model against merchants labelled by hand |
| `metrics`, `recurring`, `budget init\|set\|show`, `alerts` | Analytics |
| `report` | Monthly report with advice; also saved in `reports/` |
| `ask` | Ask the assistant (`moooney ask "how am I doing this month?"`); `--new` starts a new conversation |
| `watch` | Watches `data/excel/` and does all the work; `--once` for scheduled tasks. Keeps one backup of the database a day, the last 14 |
| `backup` | Backs up the database now (this one is not deleted by itself); `--list` shows them and `--restore <file>` goes back to one, if it is healthy and from moooney |
| `export` | Categorised transactions to CSV; `--month`, `--category`, `--out` |
| `web` | Local web app |
| `reset` | Start from scratch: deletes transactions, imports and statements; without `--yes` it only counts |
| `dedupe` | Transactions repeated between overlapping statements; removes them with `--apply` |
| `totp-secret` | Makes the secret for the second factor |
| `demo` | Made-up database to try it without real data |
| `snapshot` | The public website on GitHub Pages: the landing page and the read-only demo. Only from the cloned repository |
| `moooney --version` | Shows the installed version |

With `uv run moooney status --json`, the command writes one JSON object with stable, untranslated keys:
`transactions`, `uncategorized` and `imports` (integers), and `date_min`, `date_max` and `last_import_at`
(dates or the latest import timestamp as ISO strings, or `null` when there is no data).
They are the same aggregates for the selected currency as in the table, with no individual transaction records, account identifiers, descriptions or amounts.

## Settings files

From a clone, also with Docker, `config/`, `data/` and `reports/` are those of the repository folder. With the published
Docker image, all three are inside the `datos` volume. If moooney is installed as a package
(uvx, pipx), all three are in your user folder; `moooney web` says which when it starts:

| System | Folder |
|---|---|
| Windows | `%LOCALAPPDATA%\moooney` |
| macOS | `~/Library/Application Support/moooney` |
| Linux | `~/.local/share/moooney` (or `$XDG_DATA_HOME/moooney`) |

To choose another, `MOOONEY_HOME`. There, a new version updates the files in `config/` that you have not changed; it leaves the ones you have.
To move from a clone to the package, copy your `data`, `config` and `reports` folders into it.

| File | What for |
|---|---|
| `config/settings.yaml` | Paths, the Santander profile and other banks' profiles (`banks:`), column name aliases |
| `config/categories.yaml` | Fixed list of categories (Spanish names); the descriptions are what the model is told |
| `config/rules.yaml` | Regex → category rules for Spain, the first match wins. Those for other countries and for Bizum are inside the program (`src/moooney/categorize/paises/` and `bizum.yaml`) |
| `config/rules.local.yaml` | Your own rules (shops near you, services you use); ignored by git and wins over all the others, in any country |
| `config/llm.yaml` | Default server and models (empty). What you set in *Settings* wins |
| `config/enrichment.yaml` | Online lookups: trigger, exclusions, providers, query limit. Off by default; the switch in the web app saves your choice in `enrichment.local.yaml` (outside git). Only card purchases are looked up |
| `config/budgets.yaml` | Your monthly limits (ignored by git; `budget init` creates it). For another currency, in its folder |
| `data/.env` | What you save from *Settings*, keys included (ignored; wins over `./.env`, not over the environment) |

Another bank needs no settings: you teach it to moooney on *Import* and what it learns stays in the database
(*Import → Advanced → Learnt banks*, where you can also copy it to share it). The profiles under `banks:` in `settings.yaml` are
for Excel files that must always be recognised without asking. If the bank's description does not start with the type of transaction, as Santander's does, they need a description builder in
`ingest/banks.py` that rewrites it that way (BBVA is the example).

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-oscuro.svg">
    <img src="docs/img/logo-claro.svg" alt="moooney" width="260">
  </picture>
</h1>

**moooney, with three o's. Know how your month ends. Your bank data stays home.**

[![ci](https://github.com/scavero/moooney/actions/workflows/ci.yml/badge.svg)](https://github.com/scavero/moooney/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-0e3b2e)](LICENSE)

**English** · [Castellano](README.es.md)

Personal finance on your own computer. Give it your bank statement and it tells you where the money goes, how your
month will end and which bills have gone up. Nothing leaves your computer unless you decide to send it.

<img src="docs/img/portada-en.svg" width="100%" alt="moooney: your money made clear, your bank data at home. It reads your bank statement and tells you where the money goes, forecasts how your month ends and answers questions with an AI that runs on your own computer. Free and open source.">

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro-en-fija.jpg">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-resumen-claro-en-fija.jpg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro-en.webp">
  <img src="docs/img/clip-resumen-claro-en.webp" width="100%" alt="moooney in use: the pointer reads the balance day by day, past and forecast, then picks spending categories and the page follows them">
</picture>

**[Try it in your browser](https://scavero.github.io/moooney/en/)**, nothing to install. The demo and every clip here use
made-up data.

> [!NOTE]
> moooney starts in Spanish: once installed, press *English* at the top.

<img src="docs/img/tira-saldo.svg" width="100%" alt="">

## What it does

- **Answers first.** Each month opens with one sentence, such as “You are on track to save €47 this month”. The reasons
  are right below.
- **Forecasts your balance.** It draws the next 30 days from your salary, your bills and your usual spending, and marks
  the lowest point.
- **Shows where the money flows**, from your salary to each category. Pick one and the whole page follows it.
- **Keeps watch for you**: bills that go up, duplicate charges, income that does not arrive, budgets about to run over.
- **Compares your investments with inflation**, month by month, because that is what they have to beat.
- **Sorts every merchant into a category** and only asks about the ones it is unsure of. Your corrections stick. It reads
  Excel, CSV, OFX, QIF, MT940, CAMT.053 and Norma 43 (the Spanish bank format), and shows you how it understood the
  file before saving anything.

<table>
  <tr>
    <td width="74%">
      <picture>
        <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-importar-en-fija.jpg">
        <img src="docs/img/clip-importar-en.webp" alt="Importing a statement from a bank moooney has never seen: it reads the columns, checks that the balances add up, asks for the account name and imports it">
      </picture>
    </td>
    <td>
      <picture>
        <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-movil-en-fija.jpg">
        <img src="docs/img/clip-movil-en.webp" alt="The monthly summary on a phone">
      </picture>
    </td>
  </tr>
</table>

<img src="docs/img/tira-reparto.svg" width="100%" alt="">

## Get started

You need [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/), which installs Python for you. It works the
same on Windows, Linux and macOS.

```bash
git clone https://github.com/scavero/moooney.git
cd moooney
uv run moooney web
```

Open http://127.0.0.1:8765. You will see the demo until you import your first statement; then it goes away.
With Docker, `docker compose up -d` in the same folder.

To run it without cloning: `uvx --from git+https://github.com/scavero/moooney moooney web`. Your data goes in your user
folder, and it tells you where when it starts.

The **[user guide](docs/GUIA.md)** (in Spanish for now) covers downloading statements from each bank, connecting a model,
getting alerts on your phone and every other option.

<img src="docs/img/tira-dos-veces.svg" width="100%" alt="">

## Why trust the numbers

<img src="docs/img/cifras-en.svg" width="100%" alt="moooney in numbers. 140 of 145 public bank statements read correctly: 114 first time and 26 more after fixing the reader. 67 currencies, and two different ones are never added up. More than 900 tests on every change.">

A money app that gets it wrong is worse than none. Amounts, forecasts and any sentence with a figure in it come from
ordinary code, not from a model, and the tests check them like this:

- **Every figure is worked out twice.** A test makes up a statement, does the sums separately to the cent, and compares
  them with what the app shows on its summary, transactions, plan, trends and alerts pages
  ([`test_coherencia.py`](tests/test_coherencia.py)).
- **Ranges are as good as they claim.** Where the app promises “8 times out of 10”, 1,800 made-up series, from six months
  to three years long, check that this holds on average for each of the three months ahead. For the hardest kind of
  spending, the kind that drifts, it is right 73 times in 100 ([`test_trends.py`](tests/test_trends.py)).
- **The reader is measured on other people's files.** Of 145 public files it had never seen, it read 114 correctly first
  time, and 140 after we fixed it ([changes in 2.3.0](CHANGELOG.md)). Those files are not in the repository, so you cannot
  repeat this one; [what you can repeat](docs/RELIABILITY.md).
- **Two currencies are never added up.** It handles 67, and asks you when the file does not make clear which one it is
  ([`test_monedas.py`](tests/test_monedas.py)).
- **The flow balances.** What comes in equals what goes out, even with refunds or when you spend from savings
  ([`test_graficos.py`](tests/test_graficos.py)).
- **Nothing is counted twice.** You can upload statements that overlap, and a card purchase and its charge at the end of
  the month count only once.

## How it works

```mermaid
flowchart LR
    X["Bank<br/>statement"] --> I["Read and<br/>clean"] --> C["Categories<br/>rules, memory and,<br/>if needed, a model"] --> A["Calculations<br/>forecast, bills,<br/>budgets, alerts"] --> W["Local web app"]
    I --> D[("SQLite")]
    C --> D
    D --> A
```

The model is optional, and you choose it in *Ajustes* (settings): one on your own machine, with Ollama for example, or
any service compatible with the OpenAI API. It does only two things: suggest a category for a merchant the app does not
know, and write the answers in *Pregunta* (ask). It receives clean merchant names, amounts and monthly totals; never the
bank's original description, your balance or your account. Without a model, everything else works.

It is built with FastAPI, Jinja, HTMX, Chart.js and SQLite, with no build step, and the web app loads nothing from third
parties. The diagrams are in [ARQUITECTURA.md](docs/ARQUITECTURA.md) and the reason for each decision in
[DESIGN.md](docs/DESIGN.md), both in Spanish.

## Privacy

- The web app listens only on your computer. To open it to your network there is a username, a password and a second factor.
- Your data, keys and reports stay out of git and out of the Docker image.
- A filter rejects any text that looks like an IBAN, a card or a reference before it goes to a model, and everything that
  goes out is logged where you can see it, in *Ajustes*.
- Internet lookups are optional: what an unclear merchant is, the price of your funds, and inflation. Only that name or
  code is sent.
- `MOOONEY_OFFLINE=1` cuts off all outgoing traffic.

More in the [guide](docs/GUIA.md#privacidad), in Spanish.

## Limits

- Santander and BBVA (Spain) are tested with real statements. Any other bank is read and checked when you import it: the
  first time, look at it before you accept.
- One currency per installation, set by your first statement. A statement in another one is rejected rather than added up
  wrongly. Inflation covers only the EU, Iceland, Norway, Switzerland, the UK and the US, and only if your accounts are in that
  country's currency.
- It is for one person and one computer: there are no user accounts and no sync.

## Development

```bash
uv run pytest
uv run ruff check .
uv run moooney web --reload
```

Every push runs ruff, the tests and the image build, and publishes the demo. Changes in each version are in
[CHANGELOG.md](CHANGELOG.md) and the code rules in [AGENTS.md](AGENTS.md), both in Spanish.

## Community

- [Add your bank](docs/ADD_YOUR_BANK.md) and [how to contribute](CONTRIBUTING.md). Issues and pull requests are welcome,
  in English or Spanish. **Never attach real statements or screenshots.**
- [Roadmap](docs/ROADMAP.md), [how reliable it is](docs/RELIABILITY.md) and
  [when another tool suits you better](docs/COMPARISON.md).
- [Security](SECURITY.md) and [code of conduct](CODE_OF_CONDUCT.md).

moooney is built with help from AI. A human owner decides what goes in, and the tests run on every change.

## License

[MIT](LICENSE).

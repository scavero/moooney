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

You usually find out how the month went when it is over. moooney tells you while you can still do something about it: give it
your bank statement and it shows where the money goes, how the month will end and what has gone up. It runs on your own
computer, and nothing leaves it unless you decide to send it.

<img src="docs/img/portada-en.svg" width="100%" alt="moooney: your money made clear, your bank data at home. It reads your bank statement and tells you where the money goes, forecasts how your month ends and answers questions with an AI that runs on your own computer. Free and open source.">

**[Try it in your browser](https://moooney.app/demo/en/)**, nothing to install. The demo and every clip here use
made-up data.

<img src="docs/img/tira-saldo.svg" width="100%" alt="">

## Your month, in one sentence

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro-en-fija.jpg">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-resumen-claro-en-fija.jpg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/clip-resumen-oscuro-en.webp">
  <img src="docs/img/clip-resumen-claro-en.webp" width="100%" alt="moooney in use: the pointer reads the balance day by day, past and forecast, then picks spending categories and the page follows them">
</picture>

“You’re on track to save €45 this month.” The reasons are right below: your balance day by day, the next 30 days with your
salary and bills in place, and the path of the money from your salary to each category. Pick one and the page follows it.
It also warns you about bills that go up, duplicate charges and budgets about to run over.

## What is changing

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-tendencias-en-fija.jpg">
  <img src="docs/img/clip-tendencias-en.webp" width="100%" alt="The Trends page: income, spending and savings month by month, then which categories are going up or down and what each is expected to cost next month, with its range">
</picture>

See what comes in and what goes out, month by month. Then, category by category, what is going up, what is going down and
what to expect next month, always with a range instead of a single promise.

<details>
<summary>How trends are worked out</summary>

- **Full months only.** Half a month never counts as a cheap one.
- **Like with like.** The last 12 months against the 12 before, so Christmas or summer does not mislead. With less than two
  years of data it compares 3 months with 3 and says it is provisional. It needs at least 6.
- **A new level is not an odd month.** If a cost has stayed higher, or lower, for three months or more, it tells you since
  when. If it was one unusual month, it says that instead.
- **The forecast has to earn its place.** Three simple methods try to predict months that are already known, and the one
  that misses by least is used. Its own misses set the range, which aims to be right 8 times out of 10.

</details>

## Your financial health, from 0 to 100

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-solvencia-en-fija.jpg">
  <img src="docs/img/clip-solvencia-en.webp" width="100%" alt="The estimated financial health score, 72 out of 100, its five factors and how each one is worked out">
</picture>

How much you save, how many months your cushion would last, how steady your income is, how often you end in the red and how
much is already committed to fixed costs. You see what each one adds, how it is worked out and what would raise the score.
It is moooney’s own estimate from the transactions you import, not a bank’s credit score.

## Investments against inflation

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-inversiones-en-fija.jpg">
  <img src="docs/img/clip-inversiones-en.webp" width="100%" alt="The Investments page: a fund against inflation month by month, and where it would be in five years">
</picture>

Gaining 2% while prices go up 3% is losing. moooney compares your funds with inflation month by month and shows where you
would be in a few years if you carry on like this, with the return you choose to assume. Putting more money in never counts
as a gain.

## Local AI, if you want it

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/clip-pregunta-en-fija.jpg">
  <img src="docs/img/clip-pregunta-en.webp" width="100%" alt="Someone asks whether they can afford a €600 trip and the answer gives the balance before and after, the savings expected this month and next month’s likely spending">
</picture>

<sub>In this clip the model’s words are scripted. The figures are real app output: moooney looked them up, worked them out and
filled them in from the demo data.</sub>

**The model finds the words. Ordinary code does the sums, and checks them.** Every amount in an answer has to come from what
moooney worked out, or the answer is not shown.

The model is optional, and it can run on your own computer with [Ollama](https://ollama.com),
[LM Studio](https://lmstudio.ai) or [llama.cpp](https://github.com/ggml-org/llama.cpp). Then nothing you ask leaves it. Any
service compatible with the OpenAI API works too: you choose it in *Settings* ([how](docs/GUIDE.md#models)).
Without a model you miss *Ask*, and the merchants and repeated charges moooney is unsure of are yours to judge.

<details>
<summary>What the model receives, and what it never does</summary>

| What it is for | What it receives | What it never receives |
|---|---|---|
| Suggesting a category for a merchant moooney does not know | The clean merchant name, the kind of payment, its average amount, how often it appears and, if you turn on lookups, what was found about it online | The bank’s original description, or a name that may be a person’s: it goes hidden |
| Telling whether a repeated charge is normal | The same, with the exact amount and the days in between | Your account number |
| Answering your questions | Your question, and totals by month, category or merchant | Your balance or what your investments are worth: it leaves a gap and the app fills it in |

</details>

<img src="docs/img/tira-reparto.svg" width="100%" alt="">

## Works with your bank’s file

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

Excel, CSV, PDF with text you can select, OFX, QIF, MT940, CAMT.053 and Norma 43 (the Spanish bank format). It shows you how it understood the file before
saving anything, sorts each merchant into a category and only asks about the ones it is unsure of. Your corrections stick.

## Get started

On a Mac with an Intel processor, do step 1 only and go on to **With Docker**, below. It is one if the Apple menu → *About This Mac* says
“Intel”.

1. **Open the terminal.** Windows: press the Windows key, type `PowerShell` and press Enter. Mac: Cmd+Space, type
   `Terminal` and press Enter. Linux: Ctrl+Alt+T.
2. **Install [uv](https://docs.astral.sh/uv/)**, which brings Python with it. If you already have it, update it
   (`uv self update`, or your package manager) and go to step 4. If not, copy the line for your system, paste it and
   press Enter (on Linux, paste with Ctrl+Shift+V).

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

3. **Close the terminal and open a new one.**
4. **Start moooney.** The first time takes a while. Leave the terminal open while you use it.

   ```bash
   uvx --managed-python --from https://github.com/scavero/moooney/archive/refs/heads/main.zip moooney web
   ```

   Your browser opens; if it does not, go to http://127.0.0.1:8765. Upload your first statement, or look at the demo
   first. It starts in your browser's language if moooney has it.

**To stop it**, press Ctrl+C in the terminal. **To come back another day**, open the terminal and paste the command from
step 4: your data is still there and, if there is a new version, it downloads it by itself. It needs the Internet
([how to start it offline](docs/GUIDE.md#updating)).

**With Docker** ([how to install it](https://docs.docker.com/get-started/get-docker/)), on a PC or a 64-bit Raspberry Pi,
without cloning (a download of about 90 MB). On Windows and Mac, install **Docker Desktop** and open it before going on;
on Linux, Docker Engine. In Windows PowerShell, type `curl.exe` instead of `curl`:

```bash
curl -o compose.yml https://raw.githubusercontent.com/scavero/moooney/main/docs/compose.yml
docker compose up -d
```

Then go to http://127.0.0.1:8765. To stop it, `docker compose stop`; to come back, `docker compose up -d`.

**To read or change the code:** `git clone https://github.com/scavero/moooney.git` and, inside the folder,
`uv run moooney web`.

The **[user guide](docs/GUIDE.md)** covers downloading statements from each bank, connecting a model,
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

Built with FastAPI, Jinja, HTMX, Chart.js and SQLite, with no build step. The web app loads nothing from third parties.

<details>
<summary>The path of a statement</summary>

```mermaid
flowchart LR
    X["Bank<br/>statement"] --> I["Read and<br/>clean"] --> C["Categories<br/>rules, memory and,<br/>if needed, a model"] --> A["Calculations<br/>forecast, bills,<br/>budgets, alerts"] --> W["Local web app"]
    I --> D[("SQLite")]
    C --> D
    D --> A
```

The diagrams are in [ARCHITECTURE.md](docs/ARCHITECTURE.md) and the reason for each decision in
[DESIGN.md](docs/DESIGN.md).

</details>

## Privacy

- The web app listens only on your computer. To open it to your network there is a username, a password and a second factor.
- Your data, keys and reports stay out of git and out of the Docker image.
- A filter rejects any text that looks like an IBAN, a card or a reference before it goes to a model, and everything that
  goes out is logged where you can see it, in *Settings*.
- Internet lookups are optional: what an unclear merchant is, the price of your funds, and inflation. Only that name or
  code is sent.
- `MOOONEY_OFFLINE=1` cuts off all outgoing traffic.

More in the [guide](docs/GUIDE.md#privacy).

## Limits

- Santander and BBVA (Spain) are tested with real statements. Any other bank is read and checked when you import it: the
  first time, look at it before you accept.
- A scanned or password-protected PDF cannot be read. If your bank also offers Excel or CSV, that is the safer choice.
- Each currency is kept separately: upload a statement in another one and it gets its own accounts, which you switch to in the
  menu. Nothing is converted and there is no combined total. Inflation covers only the EU, Iceland, Norway, Switzerland, the UK and the US, and only if your accounts are in that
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

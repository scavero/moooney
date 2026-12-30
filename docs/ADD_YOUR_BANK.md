# Add your bank in 15 minutes

Many banks need nothing: open *Import* in the app, upload the statement, check how moooney read it and fix the columns if
needed. It remembers the format for next time. This guide is for when you want it to work **for everyone** on the first
try.

It covers table files: CSV, Excel, HTML tables saved as `.xls`, and QIF. OFX, CAMT.053, MT940 and Norma 43 have their
own readers, and in a PDF the table is worked out from where each word is on the page, with the same column names: open an [issue](https://github.com/scavero/moooney/issues/new/choose) instead.

## Without writing code

If you managed to import your statement, open *Import* → *Advanced* → *Learnt banks* (in Spanish: *Importar* → *Avanzado*
→ *Bancos aprendidos*), open your bank and copy the text. Paste it in a *A bank is not read well* issue. It holds column
names, date and number format and currency: no transactions and no account. Long numbers in the column names are masked;
read it anyway before pasting.

## With a test

### 1. Set up

Follow [Set up](../CONTRIBUTING.md#set-up).

### Make up a sample

Never start by editing your real file in this folder. Type a new one that has **the same shape**:

- The header row exactly as your bank writes it, and any lines above it (with invented content).
- The same separator, quotes, date format, decimal separator and way of showing expenses (minus sign, separate columns, a
  `D`/`C` column).
- Three or more invented rows, with at least one expense and one income, and one date after the 12th so day and month
  cannot be confused.
- If there is a balance column, make the sums come out: each balance is the previous one plus the amount.
- Invent every name, shop, reference and account. For an IBAN use zeros (`DE00000000000000000000`). Never a card number.

### 2. Add it to the catalogue

In [`tests/test_catalogo_bancos.py`](../tests/test_catalogo_bancos.py), add an entry to `TABLAS`: the bank's name, then the
file's encoding (usually `utf-8`; `utf-8-sig`, `cp1252` and others also work), the text, the amounts that must come out in
order (expenses negative), and the first concept or `None`. This made-up bank is a full example:

```python
    "quasar bank": ("utf-8", """Quasar Bank export
Account;QX-0000

Day of spend;Where;Out;In;Left
03/02/2026;INVENTED BAKERY;4,20;;995,80
14/02/2026;MADE UP SALARY;;1.500,00;2.495,80
28/02/2026;PRETEND POWER CO;60,00;;2.435,80
""", [-4.2, 1500, -60], "INVENTED BAKERY"),
```

moooney may rewrite the concept (a card payment becomes `COMPRA EN …`). If unsure, put `None`, or copy what the failed
test shows.

### 3. Run it

```bash
uv run pytest tests/test_catalogo_bancos.py -k quasar
```

Use a word from your bank's name after `-k`. If it passes, moooney already reads your bank: send the test anyway, so it
stays that way.

### 4. Teach it the column names

The Quasar example fails like this (messages are in Spanish):

```
ParseError: falta decir cuál es la columna de la fecha, la del importe o la del concepto
```

It means: *the date, amount or description column is missing*. Just above, the output shows what it did find:
`columnas={'fecha': 0, 'concepto': 1}`. So the date is column 0 and the description column 1, but `Out`, `In` and `Left`
are unknown.

Add the names, in lower case and separated by `|`, to their line in
[`src/moooney/ingest/columnas.py`](../src/moooney/ingest/columnas.py):

| Key | Column | Quasar adds |
|---|---|---|
| `fecha` | date | `day of spend` |
| `cargo` | money out | `out` |
| `abono` | money in | `in` |
| `saldo` | balance | `left` |
| `importe` | signed amount | |
| `concepto` | description | |

Also: `nombre` (other party), `tipo` (kind of operation), `sentido` (debit or credit), `comision` (fee), `moneda`
(currency), `fecha_valor` (value date), `estado` (status).

Run step 3 again: it passes. The Quasar lines are only an example; do not send them.

Other messages:

| Message | Meaning |
|---|---|
| `no encuentro ninguna fila con una fecha y un importe` | no row has both a date and an amount |
| `fecha con formato no reconocido` | unknown date format |
| `no entiendo el importe` | unknown amount format |
| amounts differ in the `assert` | signs or columns are read wrong |

If adding names is not enough, open an issue with your made-up sample.

### 5. Check the rest and send it

A short name like `in` could clash with another bank, so run the whole catalogue and the reader tests:

```bash
uv run pytest tests/test_catalogo_bancos.py tests/test_bancos.py
uv run ruff check .
```

Then open a pull request.

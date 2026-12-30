# How reliable is it

What has been measured, how to repeat it and what has not. Results below come from running these commands on version
2.7.0 (2026-12-30). After [setting up](../CONTRIBUTING.md#set-up), no model or network is needed for them.

All of this uses **made-up data**. It shows the code does what it claims on those cases, not how it will do on your money.

## Spending forecast ranges

The *Trends* page says spending will fall inside the range 8 times out of 10.

```bash
uv run pytest tests/test_trends.py -k ocho_de_cada_diez -s
```

The test invents 1,800 monthly series (five kinds, 6 to 38 months of history) and counts how often the real value lands in
the range:

| Group | Inside the range |
|---|---|
| 1, 2 and 3 months ahead | 80.9 %, 81.1 %, 80.2 % |
| By length of history | 78.8 % to 83.8 % |
| Steady noise, trend, seasonal, now and then | 79.4 % to 84.2 % |
| Drifting spending (the hardest) | 73.2 % |

So for spending that drifts, it misses more often than the page says: about 27 times in 100, not 20.

## Balance forecast

```bash
uv run pytest tests/test_prevision_saldo.py -s
```

The test invents 80 households with ten months of salary, bills that change, daily shopping, one-off purchases and money
from friends. It shows the app everything up to a random day and compares the forecast with what happened next. Errors
are a share of what that household spends in a month:

| Days ahead | Typical error | 9 out of 10 are under | If you assumed the balance does not change |
|---|---|---|---|
| 10 | 7.8 % | 25.5 % | 42.4 % |
| 20 | 13.1 % | 30.8 % | 69.1 % |
| 30 | 17.5 % | 41.8 % | 37.9 % |

For a household that spends €1,500 a month, the typical error at 30 days is about €260: useful to see a low point coming,
not to count on an exact figure. At 30 days it runs 3.5 % high on average.

## Statement reader

```bash
uv run pytest tests/test_bancos.py -k al_azar -s
```

480 random statements (8 seeds of 60) in invented formats: 450 are read exactly as written. The test requires that the
other 30 are rejected or flagged, with one known exception: **expenses written as positive numbers in a file with no
balance** can be read with the sign reversed. The import screen asks you to look.

```bash
uv run pytest tests/test_catalogo_bancos.py
```

Invented statements shaped like particular banks and formats; all pass.

```bash
uv run pytest tests/test_pdf_general.py
```

Invented PDF statements in layouts from several countries. Each one is also changed so that the balances no longer add up, or has them removed: the
test requires that it is never taken as checked.

### The "140 of 145" figure

The README and the [changelog](../CHANGELOG.md) say that of 145 public statements, 114 were read correctly first time and
140 after fixes. **You cannot reproduce this from the repository**: those files and the list of where they came from are not
in it. It is also not a blind result: the 140 was measured on the files used to fix the reader. Only the 114 was blind.

## The same figure everywhere

```bash
uv run pytest tests/test_coherencia.py
```

Three invented ledgers with awkward cases (refunds larger than purchases, negative months, a missing month). The test does
the sums on its own, to the cent, and compares them with what the pages, the assistant and the report show. 7 tests pass.

## All tests

```bash
uv run pytest                      # everything
uv run pytest --collect-only -q    # count them
```

## Limits

- The ranges come from each series' own past errors. A new job, a move or a large one-off purchase is not in the past.
- Under 6 complete months there is no trend or range.
- The **30-day balance forecast** has only been measured with invented households. The month-end estimate uses the same
  sums and has no measure of its own.
- Santander and BBVA (Spain) are tested with real statements, which are not in the repository. For other banks, look at
  the import screen the first time.
- Without a balance column the reader has less to check itself with.
- In a PDF the balances prove the amounts, not the dates or the descriptions: a line of text can end up in the transaction next to it.
- Automatic categories can be wrong; you can correct them.
- Currencies are never added up or converted, and those with three decimals are not supported yet. Inflation is compared only
  when your accounts are in your country's currency ([guide](GUIDE.md#country)).

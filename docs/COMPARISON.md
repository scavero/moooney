# moooney and other open tools

These are good projects, older and much more widely used than moooney. This page says when to choose each one instead.
Facts about them come from their own documentation, **checked on 2026-12-30**; follow the links for the current state.

## Choose [Actual Budget](https://actualbudget.org/) if you want to budget your money

- It is built around [envelope budgeting](https://actualbudget.org/docs/getting-started/envelope-budgeting): you give each
  category part of your income.
- It [syncs between devices](https://actualbudget.org/docs/getting-started/sync) through a server, works offline and offers
  optional end-to-end encryption.
- It can [connect to banks](https://actualbudget.org/docs/advanced/bank-sync/) through several providers, depending on the
  region.
- It [imports](https://actualbudget.org/docs/transactions/importing/) CSV, QIF, OFX, QFX and CAMT files.

moooney has monthly limits per category, not envelopes, and no sync. It can export QIF and OFX if you want to move.

## Choose [Firefly III](https://github.com/firefly-iii/firefly-iii#readme) if you want full bookkeeping

As its [README](https://github.com/firefly-iii/firefly-iii#readme) says, it is self-hosted and has double-entry
bookkeeping, your own rules, recurring transactions, piggy banks for goals, reports and a REST API. Its separate
[Data Importer](https://github.com/firefly-iii/data-importer#readme) reads CSV and CAMT.052/053 files and works with
third-party bank data providers.

Choose it if you want to control every account and automate around an API. moooney can export a CSV plus the importer's
configuration file.

## Choose [Ghostfolio](https://github.com/ghostfolio/ghostfolio#readme) if your question is about investments

It is [wealth management software](https://github.com/ghostfolio/ghostfolio#readme) for stocks, ETFs and cryptocurrencies:
several accounts, performance over different periods and portfolio risk analysis. It also has a paid hosted option.

moooney only compares what your investments are worth with inflation. It is not a portfolio tracker.

## Where moooney fits

When you want to hand over a bank statement and see how the month will end, without setting up budgets or accounting
first and without giving anyone your bank login. In exchange: one person, one computer, no currency conversion, no bank connection,
and a young project with one maintainer ([limits](RELIABILITY.md#limits)).

Something wrong or outdated here? [Open an issue](https://github.com/scavero/moooney/issues/new/choose).

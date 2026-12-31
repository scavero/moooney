# Roadmap

Where moooney is going. No dates: it is maintained by one person in their spare time, and the order may change.
Versions already released are in the [changelog](../CHANGELOG.md) (Spanish).

**Goal:** any statement from any bank becomes a clear answer, above all how your month will end, without your data
leaving home.

## Any bank: done

- [x] CSV, Excel, OFX, QIF, MT940, CAMT.053 and Norma 43 ([what was measured](RELIABILITY.md))
- [x] A screen to check how a new bank is read before anything is saved, and undo for imports
- [x] Share a bank's format without sharing transactions

## Language and currency: in progress

- [x] 67 currencies; a statement in another one gets its own accounts
- [x] All app pages in English
- [x] Category names, demo and [user guide](GUIDE.md) in English
- [x] Command line in English: help and output
- [x] Shop rules per country, and inflation beyond Spain
- [x] Accounts in several currencies, never mixed or converted

Done when someone who does not read Spanish imports a statement and can explain what the summary says.

## Install in minutes

- [x] Run with `uv` or `docker compose` (the image is built on your machine)
- [x] Published images for PC and ARM
- [ ] PyPI package
- [x] Guided first start, and upgrades tested from earlier versions
- [x] Templates for [CasaOS](catalogos/casaos.yml), [Unraid](catalogos/unraid.xml) and [TrueNAS](catalogos/truenas.yml), to be
  tried on the real systems
- [ ] Home server catalogues

Done when five people install it without help in under ten minutes.

## Identity and trust

- [x] [How reliable it is](RELIABILITY.md), [comparison](COMPARISON.md) and [security policy](../SECURITY.md)
- [x] A project page with the demo
- [ ] An outside security review

## Community

- [x] [Contributing guide](../CONTRIBUTING.md), [add your bank](ADD_YOUR_BANK.md) and issue forms
- [ ] Ten real statements from at least three countries import with no code changes. The files stay with their owners.
- [ ] The bank format catalogue as its own package, if others want to use it
- [ ] A second maintainer

## Later, and optional: connecting to banks

With each user's own provider credentials, never a service run by this project. It needs legal advice first.

## Not planned

Converting between currencies, user accounts and sync.

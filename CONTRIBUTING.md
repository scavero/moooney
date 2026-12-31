# Contributing

Issues, pull requests and comments are welcome in English or Spanish. The code, its comments and the commit messages are
in Spanish. **You don't need Spanish to add a bank format**: see [Add your bank](docs/ADD_YOUR_BANK.md). An English commit
message is fine; it may be reworded when merged.

To find your way around the code, read [the architecture](docs/ARCHITECTURE.md), which ends with a
[glossary](docs/ARCHITECTURE.md#glossary) of the Spanish names, and [the design decisions](docs/DESIGN.md).

## Set up

How the app is used is in the [user guide](docs/GUIDE.md).

You need [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/), which installs Python for you. Keep uv up to date
(`uv self update`, or your package manager): an old one cannot download the Python moooney uses. On a Mac with an Intel
processor there is no ready-built `cryptography`: use Docker to run the app.

```bash
git clone https://github.com/scavero/moooney.git   # or your fork
cd moooney
git config core.hooksPath .githooks
uv sync
uv run pytest
uv run ruff check .
uv run moooney web --demo --reload   # the app with made-up data, at http://127.0.0.1:8765
```

## Rules that matter

The full list is [AGENTS.md](AGENTS.md) (in Spanish). In short:

1. **No real data in git, issues or pull requests.** Not in tests, docs or screenshots. The hook above replaces some of it
   (IBANs, card numbers, Spanish ID numbers, personal email addresses) and stops the commit. It does not know names of
   people or shops: that is on you. Do not skip it with `--no-verify`.
2. **Code computes, models don't.** No figure on screen is calculated or written by a model.
3. **Nothing new leaves the computer** without discussing it first in an issue.
4. **Running twice does not duplicate.** The same statement imported again leaves the same data.
5. **Few dependencies.** SQLite from the standard library, no ORM, no agent frameworks.
6. A fixed bug comes with a test that fails without the fix. One topic per commit.
7. Text shown in the web app is wrapped in `_()` and translated
   ([how](docs/ARCHITECTURE.md#4-languages)).

## Review

Every pull request runs ruff and the tests on Linux, Windows and macOS, a check for real data and the Docker image build. The project owner reviews and
decides what is merged. A small change is easier to review; for a big one, open an issue first.

Security problems go in private: see [SECURITY.md](SECURITY.md). Everyone here follows the
[code of conduct](CODE_OF_CONDUCT.md).

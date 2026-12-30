# Security

## Report a problem in private

Use **[Report a vulnerability](https://github.com/scavero/moooney/security/advisories/new)** (GitHub Security
Advisories). Do not open a public issue with the details, and do not include real bank data: a made-up example is enough.
If that page is not available, open an issue that only asks for a private channel.

## Supported versions

Only the latest one. Fixes are released as a new version.

## What moooney protects, and what it does not

moooney is for **one person on their own computer**.

- The web app listens on `127.0.0.1` by default. Without a password it only answers to an IP address or `localhost`
  (or names in `MOOONEY_ALLOWED_HOSTS`), against DNS rebinding.
- If you open it to your network, set `MOOONEY_USER` and `MOOONEY_PASSWORD`; a second factor is optional. After 5 failed
  logins in 15 minutes from one address you have to wait. moooney does not provide HTTPS: put a proxy in front.
- Changes are only accepted from the app's own pages; clients that send no browser headers, such as scripts, are allowed.
- Pages load nothing from third parties.
- Text is checked before it goes to a model, and anything that looks like an IBAN, a card or a long reference is rejected.
  Pattern checks can miss things. Model and internet use is optional; `MOOONEY_OFFLINE=1` blocks both.
- **The database, the statements and the normal backups are not encrypted.** Anyone who can read your files can read
  them. Use disk encryption.
- Anyone with the password can do everything: there are no roles or separate users.

More detail: [privacy in the guide](docs/GUIA.md#privacidad) (Spanish).

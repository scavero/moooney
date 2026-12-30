#!/usr/bin/env python3
"""Avisa en una issue o un comentario que parece llevar un IBAN, una tarjeta o un extracto adjunto.

El texto es de cualquiera: se lee del fichero del evento (GITHUB_EVENT_PATH), nunca pasa por la orden de un `run:`, y el aviso
no repite nada de él. No borra ni edita: solo comenta, una vez por issue o comentario.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".githooks"))
from anonimiza import _IBAN, NUMERO, _iban, _tarjeta  # noqa: E402

# Solo ficheros subidos a GitHub: nombrar «mi_extracto.csv» no es adjuntarlo.
ADJUNTO = re.compile(
    r"https://github\.com/[\w./-]*?/files/\d+/[^\s()\"'<>\]]+?"
    r"\.(?:csv|tsv|xlsx?|xlsm|ods|pdf|ofx|qfx|qif|sta|940|mt940|xml|camt|n43|q43|c43|aeb|csb|zip)\b", re.I)


def encuentra(texto: str) -> list[str]:
    """Qué clases de dato parece llevar, en inglés. Nunca el dato."""
    out = []
    if any(_iban(m) for m in _IBAN.findall(texto)):
        out.append("a bank account number (IBAN)")
    if any(_tarjeta(re.sub(r"\D", "", m)) for m in NUMERO.findall(texto)):
        out.append("a card number")
    if ADJUNTO.search(texto):
        out.append("an attached statement-like file")
    return out


def aviso(hallado: list[str], marca: str, repo: str) -> str:
    return f"""{marca}
**Please check this: it looks like it contains {", ".join(hallado)}.**

This repository is public. If it is real data:

1. Edit the text and remove it.
2. Then delete the old version from the edit history ("edited" menu, pick the revision, delete it).
3. Removing a link may not delete the attached file, and public uploads can be opened without signing in: ask
   [GitHub Support](https://support.github.com/) to delete it.
4. If it was a card number, tell your bank.

A made-up sample is enough: see [how to make one up](https://github.com/{repo}/blob/HEAD/docs/ADD_YOUR_BANK.md#make-up-a-sample). This check is
automatic and can be wrong; if your data is made up, ignore it.

*En castellano: parece que hay un dato bancario real. Bórralo (también del historial de ediciones) y usa uno inventado.*"""


def gh(*args: str) -> str:
    return subprocess.run(["gh", "api", *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def main() -> int:
    evento = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    issue, comentario = evento["issue"], evento.get("comment")
    origen = comentario or issue
    hallado = encuentra(f"{'' if comentario else issue.get('title') or ''}\n{origen.get('body') or ''}")
    if not hallado:
        return 0
    marca = f"<!-- revisa-datos:{int(origen['id'])} -->"
    repo = os.environ["GITHUB_REPOSITORY"]
    ruta = f"repos/{repo}/issues/{int(issue['number'])}/comments"
    if marca not in gh("--paginate", ruta, "--jq", ".[].body"):
        gh(ruta, "-f", f"body={aviso(hallado, marca, repo)}")
        print("aviso puesto")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Crea `publicadas.json.xz`: una base inventada hecha con el código de cada versión publicada, y las cifras que daba esa versión.

Al publicar una versión se añade aquí (la 2.0.0 no tiene etiqueta) y se ejecuta: uv run tests/bases/genera.py
"""

import json
import lzma
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

VERSIONES = {"2.0.0": "44d3509", **{v: f"v{v}" for v in ("2.1.0", "2.2.0", "2.3.0", "2.4.0", "2.5.0", "2.6.0", "2.7.0", "2.8.0", "2.9.0", "2.10.0", "2.10.1", "2.10.2", "2.10.3")}}
AQUI = Path(__file__).resolve().parent

# Lo ejecuta el código de cada versión: la demo, con un comercio corregido a mano y un movimiento apartado.
DENTRO = """
import json, sys
from pathlib import Path
from moooney.analytics import forecast, metrics, periods
from moooney.categorize.normalize import keys_version
from moooney.categorize.taxonomy import load_taxonomy
from moooney.db import repo
from moooney.demo import build_demo
from moooney.web import service

demo = Path(sys.argv[1])
build_demo(demo, source_config=Path("config"))
conn = repo.connect(demo / "moooney.db")
with conn:  # como una base de verdad: con la versión de sus claves apuntada
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('keys_version', ?)", (keys_version(),))
service.set_merchant_category(conn, load_taxonomy(Path("config/categories.yaml")), "PIZZERIA LUNA", "Ocio", None)
repo.remove_transaction(conn, conn.execute("SELECT MAX(id) FROM transactions WHERE amount = -31").fetchone()[0], "duplicado", now="2026-10-10T12:00:00")
service.refresh_alerts(conn, service.Paths(demo / "config"))
hoy = periods.as_of_date(conn)
cifras = {m: [round(v, 2) for v in (s.income, s.expenses, s.net, sum(
    forecast.account_balance(conn, a["account"], periods.month_bounds(m)[1]) for a in repo.accounts(conn)))]
    for (m,) in conn.execute("SELECT DISTINCT substr(date, 1, 7) FROM transactions ORDER BY 1")
    for s in [metrics.monthly_summary(conn, m, as_of=hoy)]}
print(json.dumps({"cifras": cifras, "sql": list(conn.iterdump())}, ensure_ascii=False))
"""


def main() -> None:
    bases = {}
    for version, ref in VERSIONES.items():
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "archive", "-o", f"{tmp}/codigo.tar", ref, "src", "config"], check=True, cwd=AQUI.parents[1])
            with tarfile.open(f"{tmp}/codigo.tar") as t:
                t.extractall(tmp, filter="data")
            limpio = {k: v for k, v in os.environ.items() if not k.startswith("MOOONEY_")}
            r = subprocess.run([sys.executable, "-c", DENTRO, f"{tmp}/demo"], cwd=tmp, env={**limpio, "PYTHONPATH": f"{tmp}/src"},
                               check=True, capture_output=True, text=True)
        bases[version] = json.loads(r.stdout)
        print(version, len(bases[version]["cifras"]), "meses")
    (AQUI / "publicadas.json.xz").write_bytes(lzma.compress(json.dumps(bases, ensure_ascii=False).encode(), preset=9))


if __name__ == "__main__":
    main()

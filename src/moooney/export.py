"""Exportación de movimientos categorizados a CSV.

Formato pensado para abrirse en Excel en español: separador `;`, decimales con coma,
UTF-8 con BOM. Misma selección de filtros que la página de movimientos.
"""

import csv
import io
import sqlite3
from pathlib import Path

from moooney.web.queries import transactions_all

COLUMNAS = [
    "fecha", "concepto", "comercio", "categoria", "subcategoria", "flujo",
    "importe", "saldo", "cuenta", "fuente", "confianza",
]


def _num(v: float | None) -> str:
    return "" if v is None else f"{v:.2f}".replace(".", ",")


def transactions_csv(
    conn: sqlite3.Connection, *, month: str | None = None, category: str | None = None,
    flow: str | None = None, key: str | None = None, q: str | None = None,
    account: str | None = None, dates: tuple[str, str] | None = None,
) -> tuple[str, int]:
    """Devuelve (texto CSV, número de filas) de los movimientos que cumplen el filtro."""
    rows = transactions_all(conn, month=month, category=category, flow=flow, key=key, q=q,
                            account=account, dates=dates)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\n")
    w.writerow(COLUMNAS)
    for t in rows:
        w.writerow([
            t["date"], _texto(t["concept"]), _texto(t["concept_clean"]), _texto(t["category"]),
            _texto(t["subcategory"]), t["flow_type"] or "", _num(t["amount"]), _num(t["balance"]),
            _texto(t["account"]), t["source"] or "", _num(t["confidence"]),
        ])
    return buf.getvalue(), len(rows)


def _texto(v: str | None) -> str:
    """Un texto que empieza por = + - @ se ejecutaría como fórmula al abrir el CSV en Excel: se le antepone
    una comilla (el concepto de una transferencia lo escribe quien la envía)."""
    v = v or ""
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def export_filename(*, month: str | None = None, category: str | None = None) -> str:
    partes = ["moooney-movimientos"]
    if month:
        partes.append(month)
    if category:
        partes.append(category.lower().replace(" ", "-"))
    return "-".join(partes) + ".csv"


def write_csv(conn: sqlite3.Connection, path: Path, **filters) -> int:
    texto, n = transactions_csv(conn, **filters)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(texto, encoding="utf-8-sig")
    return n

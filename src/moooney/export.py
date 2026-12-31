"""Exportación de movimientos categorizados: CSV (Excel, Firefly III), QIF y OFX (Actual Budget y otras apps).

Formato pensado para abrirse en Excel en español: separador `;`, decimales con coma,
UTF-8 con BOM. Misma selección de filtros que la página de movimientos.
"""

import csv
import io
import re
import sqlite3
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from moooney.analytics.forecast import account_balance
from moooney.db.repo import COVERED_FLOW
from moooney.monedas import actual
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


def export_filename(*, month: str | None = None, category: str | None = None, moneda: str | None = None) -> str:
    partes = ["moooney-movimientos"]
    if moneda:
        partes.append(moneda)
    if month:
        partes.append(month)
    if category:
        # va en una cabecera, que solo admite latin-1 y ni un salto de línea
        partes.append(re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", category.lower()).encode("ascii", "ignore").decode()).strip("-") or "categoria")
    return "-".join(partes) + ".csv"


def write_csv(conn: sqlite3.Connection, path: Path, **filters) -> int:
    texto, n = transactions_csv(conn, **filters)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(texto, encoding="utf-8-sig")
    return n


def transactions_qif(conn: sqlite3.Connection, **filtro) -> tuple[str, int]:
    """QIF de cuenta bancaria (Actual Budget lo importa; al importar se elige el formato de fecha AAAA-MM-DD).
    Comercio como beneficiario, categoría y concepto original como nota. Un QIF es una sola cuenta: si van las compras de la
    tarjeta, el cobro que las paga desde el banco se deja fuera, o contarían dos veces."""
    rows = transactions_all(conn, **filtro)
    if len({t["account"] for t in rows}) > 1:
        rows = [t for t in rows if t["flow_type"] != COVERED_FLOW]
    out = ["!Type:Bank"]
    for t in rows:
        out += [f"D{t['date']}", f"T{t['amount']:.2f}", f"P{_una_linea(t['concept_clean'] or t['concept'])}"]
        if t["category"]:
            out.append(f"L{_una_linea(t['category'])}")
        out += [f"M{_una_linea(t['concept'])}", "^"]
    return "\n".join(out) + "\n", len(rows)


def transactions_ofx(conn: sqlite3.Connection, **filtro) -> tuple[str, int]:
    """OFX 2 (XML) con un identificador estable por movimiento (FITID): reimportarlo en Actual no duplica. Es la huella del
    movimiento y no su número de fila, que cambia al apartarlo y restaurarlo y se reutiliza."""
    from xml.sax.saxutils import escape

    rows = transactions_all(conn, **filtro)
    cuentas = sorted({t["account"] or "moooney" for t in rows}) or ["moooney"]
    bloques = []
    for cuenta in cuentas:
        mias = [t for t in rows if (t["account"] or "moooney") == cuenta]
        movs = "".join(
            f"<STMTTRN><TRNTYPE>{'CREDIT' if t['amount'] > 0 else 'DEBIT'}</TRNTYPE>"
            f"<DTPOSTED>{t['date'].replace('-', '')}</DTPOSTED><TRNAMT>{t['amount']:.2f}</TRNAMT>"
            f"<FITID>moooney-{t['fingerprint']}</FITID><NAME>{escape((t['concept_clean'] or t['concept'] or '')[:32])}</NAME>"
            f"<MEMO>{escape(_una_linea(t['concept'])[:255])}</MEMO></STMTTRN>" for t in mias)
        desde = mias[0]["date"].replace("-", "") if mias else ""
        hasta = mias[-1]["date"].replace("-", "") if mias else ""
        # el OFX exige un saldo final: el de la cuenta ese día (las tarjetas no tienen: 0)
        saldo = account_balance(conn, cuenta, mias[-1]["date"] if mias else None) or 0.0
        bloques.append(
            f"<STMTTRNRS><TRNUID>{escape(cuenta)}</TRNUID><STATUS><CODE>0</CODE><SEVERITY>INFO</SEVERITY></STATUS>"
            f"<STMTRS><CURDEF>{actual().codigo}</CURDEF><BANKACCTFROM><BANKID>moooney</BANKID><ACCTID>{escape(cuenta)}</ACCTID>"
            f"<ACCTTYPE>CHECKING</ACCTTYPE></BANKACCTFROM><BANKTRANLIST><DTSTART>{desde}</DTSTART>"
            f"<DTEND>{hasta}</DTEND>{movs}</BANKTRANLIST>"
            f"<LEDGERBAL><BALAMT>{saldo:.2f}</BALAMT><DTASOF>{hasta}</DTASOF></LEDGERBAL></STMTRS></STMTTRNRS>")
    texto = ('<?xml version="1.0" encoding="UTF-8"?>\n<?OFX OFXHEADER="200" VERSION="220" SECURITY="NONE" '
             'OLDFILEUID="NONE" NEWFILEUID="NONE"?>\n<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0</CODE>'
             f'<SEVERITY>INFO</SEVERITY></STATUS><DTSERVER>{datetime.now(UTC):%Y%m%d%H%M%S}</DTSERVER>'
             '<LANGUAGE>SPA</LANGUAGE></SONRS></SIGNONMSGSRSV1>'
             f"<BANKMSGSRSV1>{''.join(bloques)}</BANKMSGSRSV1></OFX>\n")
    return texto, len(rows)


def _una_linea(v: str | None) -> str:
    return " ".join((v or "").split())


# Configuración del Firefly III Data Importer para el CSV de moooney (columnas en el orden de COLUMNAS).
FIREFLY_IMPORTER = {
    "version": 3, "source": "moooney", "content_type": "csv", "flow": "file",
    "date": "Y-m-d", "delimiter": "semicolon", "headers": True, "rules": True, "add_import_tag": True,
    "duplicate_detection_method": "classic", "ignore_duplicate_lines": True,
    "roles": ["date_transaction", "description", "opposing-name", "category-name", "tags-space", "_ignore",
              "amount", "_ignore", "_ignore", "_ignore", "_ignore"],
    "do_mapping": [False] * len(COLUMNAS), "mapping": [],
}

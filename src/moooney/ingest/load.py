"""Carga de ficheros Excel en SQLite: CSV limpio, huellas e imports.

Deduplicación entre ficheros que se solapan:

- Clave de un movimiento con saldo (cuentas): (cuenta, fecha, importe, saldo). El saldo tras
  el movimiento lo identifica aunque el concepto cambie de una exportación a otra (el
  Santander no escribe igual el concepto en todos sus informes). Tampoco la fecha: un cargo del
  sábado puede salir el lunes en el extracto siguiente, así que con mismo importe y mismo saldo
  se admiten `DIAS_FECHA` días de diferencia entre un fichero y otro.
- Sin saldo (tarjeta): (cuenta, fecha, importe). El concepto no cuenta: el Santander tiene dos formatos de
  extracto de tarjeta y no escriben igual el comercio.
- La misma cuenta puede llegar por un formato con saldo y por otro sin él (un Excel y un OFX). Entonces basta con que
  coincidan cuenta, día e importe, y también se cuentan: cada fila de la base responde por una sola del fichero.
- Una clave puede repetirse de verdad: dos cafés iguales el mismo día en la tarjeta, o en la
  cuenta un cargo, su devolución y otra vez el cargo, que deja el mismo saldo (los
  saldos encadenan fila a fila). Por eso se cuentan: si un fichero trae la
  clave n veces y la base ya tiene m, entran n - m. Reimportar no duplica y no se pierde nada.
  La primera aparición conserva la huella de siempre; la k-ésima lleva «#k».
"""

import csv
import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from moooney import espacios, monedas, pais
from moooney.categorize.keys import backfill_clean_keys
from moooney.config import Settings
from moooney.db import repo
from moooney.idioma import _
from moooney.ingest import perfil as perfiles
from moooney.ingest.detect import list_excel_files, sha256_file
from moooney.ingest.leer import leer_extracto
from moooney.ingest.parse_santander import TARGET_COLUMNS_FULL, InspectResult, ParseError
from moooney.ingest.upload import guarda

DIAS_FECHA = 5  # un puente: lo que puede moverse la fecha de un movimiento de un extracto a otro


def fingerprint(account: str, iso_date: str, amount: float, concept: str, balance: float | None) -> str:
    """sha1(account|date|amount|concept|balance). El saldo desambigua iguales del mismo dia."""
    bal = "" if balance is None else f"{balance:.2f}"
    payload = f"{account}|{iso_date}|{amount:.2f}|{concept}|{bal}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


@dataclass
class IngestOutcome:
    filename: str
    sha256: str
    rows_total: int
    rows_new: int
    date_min: str | None
    date_max: str | None
    csv_path: Path | None = None
    skipped: bool = False
    error: str | None = None  # no se pudo leer (formato no reconocido); el resto sigue
    rows_incomplete: int = 0  # filas sin fecha o sin importe: no se cargan, se avisa
    rows_discarded: int = 0  # pendientes o rechazadas según el banco


def dedup_key(account: str, iso_date: str, amount: float, concept: str, balance: float | None) -> tuple:
    """Identidad de un movimiento para comparar ficheros que se solapan (ver docstring)."""
    if balance is None:
        return ("sin_saldo", account, iso_date, round(amount, 2))
    # Importe 0 no mueve el saldo: ahí el concepto sí hace falta para distinguir.
    return ("saldo", account, iso_date, round(amount, 2), round(balance, 2), concept if amount == 0 else "")


def _sin_fecha(key: tuple) -> tuple:
    return key[:2] + key[3:]


def _saca_igual(fechas: list[str], dia: str, dias: int) -> str | None:
    """Quita de `fechas` la del mismo día o, si no la hay, la más cercana a `dias` o menos. None si no hay."""
    def lejos(f: str) -> int:
        return abs((date.fromisoformat(f) - date.fromisoformat(dia)).days)

    mejor = min(fechas, key=lejos, default=None)
    if mejor is None or lejos(mejor) > dias:
        return None
    fechas.remove(mejor)
    return mejor


def _existing_dates(conn, key: tuple) -> list[str]:
    """Fechas de lo que ya hay con esa clave, sin mirar la fecha."""
    if key[0] == "saldo":
        _, account, _, amount, balance, concept = key
        where, args = "ROUND(balance, 2) = ?", [account, amount, balance]
        if amount == 0:
            where += " AND concept = ?"
            args.append(concept)
    else:
        _, account, _, amount = key
        where, args = "1", [account, amount]  # con saldo o sin él
    # los apartados (borrados o duplicados) también cuentan: reimportar el extracto no los devuelve
    return [r[0] for t in ("transactions", "transactions_removed") for r in conn.execute(
        f"SELECT date FROM {t} WHERE account = ? AND ROUND(amount, 2) = ? AND {where}", args)]


def select_new_rows(conn, rows: list[dict]) -> list[dict]:
    """Filas del fichero que aún no están en la base, con huellas únicas para las repetidas."""
    by_key: dict[tuple, list[dict]] = {}
    for r in rows:
        by_key.setdefault(dedup_key(r["account"], r["date"], r["amount"], r["concept"], r["balance"]), []).append(r)
    ya: dict[tuple, list[str]] = {}
    sin_saldo: dict[tuple, list[str]] = {}  # (cuenta, importe) → fechas de lo que entró por un formato sin saldo
    faltan = []
    for key, group in by_key.items():  # primero los del mismo día, para que uno movido no ocupe su sitio
        if len(group) > 1:  # las ya cargadas, delante: así la que entra es la que falta
            group.sort(key=lambda r: conn.execute(
                "SELECT 1 FROM transactions WHERE fingerprint = ?", (r["fingerprint"],)).fetchone() is None)
        fechas = ya.setdefault(_sin_fecha(key), _existing_dates(conn, key) if _sin_fecha(key) not in ya else [])
        faltan += [(key, k, r) for k, r in enumerate(group, start=1) if _saca_igual(fechas, r["date"], 0) is None]
    # La primera conserva la huella de siempre (bases ya cargadas); las repeticiones
    # legítimas de una tarjeta llevan su número de aparición.
    nuevas = []
    for key, k, r in faltan:
        if key[0] == "saldo":
            if _saca_igual(ya[_sin_fecha(key)], r["date"], DIAS_FECHA) is not None:
                continue
            cuenta = (r["account"], round(r["amount"], 2))
            if cuenta not in sin_saldo:
                sin_saldo[cuenta] = [f for (f,) in conn.execute(
                    "SELECT date FROM (SELECT date, account, amount, balance FROM transactions UNION ALL"
                    " SELECT date, account, amount, balance FROM transactions_removed)"
                    " WHERE account = ? AND ROUND(amount, 2) = ? AND balance IS NULL", cuenta)]
            if _saca_igual(sin_saldo[cuenta], r["date"], 0) is not None:
                continue
        nuevas.append(r if k == 1 else {**r, "fingerprint": r["fingerprint"] + f"#{k}"})
    return nuevas


def _write_clean_csv(movs: list[dict], clean_dir: Path, sha256: str) -> Path:
    from moooney.export import _texto  # aquí: export importa de la web, que importa de este

    clean_dir.mkdir(parents=True, exist_ok=True)
    out = clean_dir / f"{date.today():%Y%m%d}_{sha256[:8]}.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, TARGET_COLUMNS_FULL, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for m in movs:
            w.writerow(m | {"concept": _texto(m["concept"]), "amount": f"{m['amount']:.2f}", "balance": "" if m["balance"] is None else f"{m['balance']:.2f}"})
    return out


def _tx_row(r: dict, created_at: str) -> dict:
    return {
        "fingerprint": fingerprint(r["account"], r["date"], r["amount"], r["concept"], r["balance"]),
        "date": r["date"],
        "value_date": r["value_date"],
        "concept": r["concept"],
        "amount": r["amount"],
        "balance": r["balance"],
        "account": r["account"],
        "created_at": created_at,
    }


class MonedaDudosa(ParseError):
    """Solo pone un símbolo de varios países: lo aclara la persona en «Importar»."""


class OtraMoneda(ParseError):
    """No es la de esta base: va en la suya (espacios.py)."""

    def __init__(self, codigo: str, suya: str):
        cual = f"{monedas.nombre(monedas.MONEDAS[codigo])} ({codigo})"
        super().__init__(_("está en {moneda} y estas cuentas, en {tuya}: no se mezclan. Súbelo en «Importar» para llevarlas aparte",
                           moneda=cual, tuya=monedas.nombre(monedas.MONEDAS[suya])))
        self.codigo = codigo


def moneda_para(conn, leida: str | None) -> str:
    """El código de la moneda con la que entra un extracto, o ParseError si no puede ser: una base con movimientos solo admite la suya."""
    suya = monedas.guardada(conn)
    if leida is None or leida == suya or suya in monedas.AMBIGUOS.get(leida, ()):
        return suya
    if leida not in monedas.MONEDAS:
        raise MonedaDudosa(_("pone «{símbolo}», que usan varios países: súbelo en «Importar» para decir qué moneda es", símbolo=leida))
    if monedas.fijada(conn) or conn.execute("SELECT EXISTS (SELECT 1 FROM transactions) OR EXISTS (SELECT 1 FROM transactions_removed)").fetchone()[0]:
        raise OtraMoneda(leida, suya)
    return leida


def moneda_del_extracto(conn, r: InspectResult, sha256: str) -> str:
    """`moneda_para` de un extracto leído. Con varias monedas abiertas, si el fichero no dice la suya ni es de una cuenta conocida se
    pregunta: darlo por bueno metería unos dólares entre los euros."""
    moneda = moneda_para(conn, r.moneda)
    if monedas.fijada(conn) and r.moneda_escrita not in monedas.MONEDAS and not perfiles.del_fichero(conn, sha256):
        conocidas = {c for (c,) in conn.execute("SELECT DISTINCT account FROM transactions UNION SELECT DISTINCT account FROM transactions_removed")}
        if not {m["account"] for m in r.movs} <= conocidas:
            raise MonedaDudosa(_("no dice en qué moneda está: súbelo en «Importar» para elegirla"))
    return moneda


def ingest_file(path: Path, conn, settings: Settings) -> IngestOutcome:
    """Parsea un Excel, escribe el CSV limpio e inserta las huellas nuevas."""
    sha256 = sha256_file(path)
    if repo.get_import_by_hash(conn, sha256) is not None:
        return IngestOutcome(path.name, sha256, 0, 0, None, None, skipped=True)

    result = leer_extracto(path, settings.profiles, conn)
    moneda = moneda_del_extracto(conn, result, sha256)
    movs = result.movs
    rows_total = len(movs)
    date_min = min((m["date"] for m in movs), default=None)
    date_max = max((m["date"] for m in movs), default=None)

    csv_path = _write_clean_csv(movs, settings.paths.clean_dir, sha256)

    now = datetime.now(UTC).isoformat(timespec="seconds")
    try:  # todo o nada: si algo falla a mitad, el extracto no queda marcado como importado
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('moneda', ?)", (moneda,))
        if pais.guardado(conn) is None:
            pais.pon(conn, pais.deduce(result.bank, moneda))
        out = _insert(conn, path, sha256, movs, now, rows_total, date_min, date_max, csv_path)
    except BaseException:
        conn.rollback()
        raise
    monedas.al_abrir(conn)
    out.rows_incomplete, out.rows_discarded = result.incompletas, result.descartadas
    return out


def _insert(conn, path: Path, sha256: str, movs: list[dict], now: str, rows_total: int,
            date_min: str | None, date_max: str | None, csv_path: Path) -> IngestOutcome:
    import_id = repo.insert_import(
        conn,
        sha256=sha256,
        filename=path.name,
        imported_at=now,
        rows_total=rows_total,
        rows_new=0,
        date_min=date_min,
        date_max=date_max,
    )
    tx_rows = [_tx_row(m, now) for m in movs]
    rows_new = repo.insert_transactions(conn, select_new_rows(conn, tx_rows), import_id)
    conn.execute("UPDATE imports SET rows_new = ? WHERE id = ?", (rows_new, import_id))
    conn.commit()
    backfill_clean_keys(conn)  # las páginas cuentan con el nombre del comercio, aunque luego no se categorice
    return IngestOutcome(path.name, sha256, rows_total, rows_new, date_min, date_max, csv_path)


def ingest_directory(directory: Path, conn, settings: Settings) -> list[IngestOutcome]:
    """Ingiere todos los Excel nuevos del directorio. Idempotente por SHA-256."""
    outcomes = []
    for path in list_excel_files(directory):
        try:
            try:
                outcomes.append(ingest_file(path, conn, settings))
            except OtraMoneda as e:
                outcomes.append(IngestOutcome(path.name, "", 0, 0, None, None, error=_pasa_a_su_moneda(path, settings, e)))
        except Exception as e:  # noqa: BLE001 — un fichero ilegible o dañado no bloquea a los demás
            msg = str(e) if isinstance(e, ParseError) else f"{type(e).__name__}: {e}"
            try:
                h = sha256_file(path)
            except OSError:
                h = ""
            outcomes.append(IngestOutcome(path.name, h, 0, 0, None, None, error=msg))
    repo.mark_card_settlements(conn)
    return outcomes


def _pasa_a_su_moneda(path: Path, settings: Settings, e: OtraMoneda) -> str:
    """Un extracto dejado en la carpeta de otra moneda pasa a la de la suya, si está abierta. Abrirla lo decide la persona. Devuelve qué ha pasado."""
    if (clave := espacios.busca(settings, e.codigo)) is None:
        return str(e)
    guarda(espacios.todos(settings)[clave].paths.excel_dir, path.name, path.name, path.read_bytes())
    path.unlink()
    return _("está en {moneda}: lo he pasado a la carpeta de esa moneda", moneda=monedas.nombre(monedas.MONEDAS[e.codigo]))


def find_overlap_duplicates(conn) -> list[int]:
    """Movimientos con saldo que entraron dos veces porque dos extractos solapados escribían distinto
    el concepto (cargas anteriores a 1.5.1) o la fecha (`DIAS_FECHA`). Devuelve los id sobrantes.

    Solo se consideran las filas sin «#k» (las repeticiones contadas son legítimas). Se queda la
    primera que se cargó. Cada fila de una importación solo puede ser copia de una de otra anterior:
    las repeticiones dentro del mismo fichero son de verdad.
    """
    rows = conn.execute(
        "SELECT id, account, date, amount, balance, concept, import_id FROM transactions"
        " WHERE balance IS NOT NULL AND fingerprint NOT LIKE '%#%' ORDER BY id"
    ).fetchall()
    grupos: dict[tuple, dict] = {}
    for r in rows:
        key = dedup_key(r["account"], r["date"], r["amount"], r["concept"], r["balance"])
        grupos.setdefault(_sin_fecha(key), {}).setdefault(r["import_id"], []).append(r)
    sobran = []
    for por_import in grupos.values():
        quedan: list[str] = []
        for filas in por_import.values():  # en orden de carga: los id crecen
            libres, nuevas = list(quedan), []
            otro_dia = [r for r in filas if _saca_igual(libres, r["date"], 0) is None]
            for r in otro_dia:
                if _saca_igual(libres, r["date"], DIAS_FECHA) is None:
                    nuevas.append(r)
            ids = {r["id"] for r in nuevas}
            sobran += [r["id"] for r in filas if r["id"] not in ids]
            quedan += [r["date"] for r in nuevas]
    return sorted(sobran)


def balance_gaps(conn) -> list[dict]:
    """Sitios donde los saldos no encadenan: el saldo de partida de cada movimiento tiene que ser el
    final de otro. `falta` es lo que habría que sumar entre `desde` y `hasta` (si es un movimiento
    repetido, su importe con el signo cambiado)."""
    por_cuenta: dict[str, list] = {}
    for r in conn.execute("SELECT account, date, amount, balance FROM transactions WHERE balance IS NOT NULL"
                          " ORDER BY date, id"):
        por_cuenta.setdefault(r["account"], []).append(r)
    huecos = []
    for cuenta, filas in por_cuenta.items():
        abren: dict[float, list[str]] = {}
        for r in filas:
            abren.setdefault(round(r["balance"] - r["amount"], 2), []).append(r["date"])
        finales = []
        for r in filas:
            sitios = abren.get(round(r["balance"], 2))
            if sitios:
                sitios.remove(min(sitios, key=lambda f: abs((date.fromisoformat(f) - date.fromisoformat(r["date"])).days)))
            else:
                finales.append((r["date"], round(r["balance"], 2)))
        inicios = sorted((f, saldo) for saldo, fechas in abren.items() for f in fechas)
        # el primer inicio y el último final son los extremos del extracto
        for (desde, a), (hasta, b) in zip(sorted(finales)[:-1], inicios[1:], strict=False):
            huecos.append({"account": cuenta, "desde": min(desde, hasta), "hasta": max(desde, hasta), "falta": round(b - a, 2)})
    return huecos


def recover_missing(conn, settings: Settings) -> int:
    """Relee todos los Excel de la carpeta (también los ya importados) y añade los movimientos
    que falten. Recupera las repeticiones legítimas que la huella antigua juntaba en una."""
    total = 0
    for path in list_excel_files(settings.paths.excel_dir):
        try:
            movs = leer_extracto(path, settings.profiles, conn).movs
        except Exception:  # noqa: BLE001 — ilegible o dañado: lo informa la ingesta normal
            continue
        sha256 = sha256_file(path)
        imp = repo.get_import_by_hash(conn, sha256)
        if imp is None:
            continue  # aún sin importar: lo hará la ingesta normal
        rows = [_tx_row(m, imp["imported_at"]) for m in movs]
        n = repo.insert_transactions(conn, select_new_rows(conn, rows), imp["id"])
        if n:
            conn.execute("UPDATE imports SET rows_new = rows_new + ? WHERE id = ?", (n, imp["id"]))
            conn.commit()
        total += n
    return total


def undo_import(conn, settings: Settings, import_id: int) -> tuple[int, int, list[str]]:
    """Deshace una importación: quita sus movimientos, su fichero de la carpeta (si se quedase, volvería a entrar) y su apunte.

    Un movimiento que también viene en otro extracto se cargó con el primero de los dos, así que al terminar se releen los demás y
    vuelve a entrar con el suyo. Devuelve (quitados, recuperados, extractos solapados que ya no están en la carpeta: lo que
    compartieran con este no se puede recuperar). La copia de la base la hace quien llama."""
    imp = conn.execute("SELECT * FROM imports WHERE id = ?", (import_id,)).fetchone()
    if imp is None:
        raise ValueError(_("esa importación ya no está"))
    carpeta = settings.paths.excel_dir
    ficheros = {sha256_file(p): p for p in list_excel_files(carpeta)} if carpeta.is_dir() else {}
    perdidos = [r["filename"] for r in conn.execute(
        "SELECT * FROM imports WHERE id != ? AND rows_new < rows_total AND date_min <= ? AND date_max >= ?",
        (import_id, imp["date_max"], imp["date_min"])) if r["sha256"] not in ficheros]
    if imp["sha256"] in ficheros:
        ficheros[imp["sha256"]].unlink(missing_ok=True)
    for f in settings.paths.clean_dir.glob(f"*_{imp['sha256'][:8]}.csv"):
        f.unlink(missing_ok=True)
    with conn:
        for (tx,) in conn.execute("SELECT id FROM transactions WHERE import_id = ?", (import_id,)).fetchall():
            conn.execute("DELETE FROM alerts WHERE transaction_id = ? OR dedup_key LIKE ? OR dedup_key LIKE ?",
                         (tx, f"duplicate_charge|{tx}|%", f"duplicate_charge|%|{tx}"))
        n = conn.execute("DELETE FROM transactions WHERE import_id = ?", (import_id,)).rowcount
        conn.execute("DELETE FROM transactions_removed WHERE import_id = ?", (import_id,))
        conn.execute("DELETE FROM import_profiles WHERE sha256 = ?", (imp["sha256"],))
        conn.execute("DELETE FROM imports WHERE id = ?", (import_id,))
    recuperados = recover_missing(conn, settings)
    monedas.al_abrir(conn)  # si no queda nada, ya no hay moneda
    return n, recuperados, perdidos


def remove_overlap_duplicates(conn, ids: list[int]) -> int:
    with conn:
        conn.executemany("DELETE FROM alerts WHERE transaction_id = ?", [(i,) for i in ids])
        conn.executemany("DELETE FROM transactions WHERE id = ?", [(i,) for i in ids])
    return len(ids)

"""Acceso a SQLite con la biblioteca estándar, sin ORM."""

import re
import sqlite3
from bisect import bisect_left
from datetime import date, timedelta
from importlib.resources import files
from itertools import accumulate, product
from pathlib import Path

from moooney import monedas
from moooney.db.backup import antes_de_actualizar, fichero_real
from moooney.db.lock import pipeline_lock
from moooney.idioma import _

# Versión de la base (`PRAGMA user_version`): se sube con cada cambio de schema.sql o de `_migrate`. Hasta la 2.7.0 todas llevan un 0.
ESQUEMA = 1
_SCHEMA_OK: set[str] = set()


class BaseInservible(sqlite3.DatabaseError):
    """La base está bien, pero abrirla con esta versión podría estropearla: no se toca."""


def version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def connect(db_path: Path, *, check_same_thread: bool = True, factory: type[sqlite3.Connection] = sqlite3.Connection) -> sqlite3.Connection:
    """Abre (o crea) la base de datos y aplica el esquema si no existe."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(fichero_real(db_path), check_same_thread=check_same_thread, timeout=30, factory=factory)
    try:
        _prepara(conn, db_path)
    except BaseException:
        conn.close()
        raise
    monedas.al_abrir(conn)
    return conn


def _prepara(conn: sqlite3.Connection, db_path: Path) -> None:
    conn.row_factory = sqlite3.Row
    if (v := version(conn)) > ESQUEMA:
        raise BaseInservible(_("{base} es de una versión de moooney más nueva que esta. Actualiza moooney para abrirla; no se ha tocado nada.", base=db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL: quien lee no bloquea a quien escribe (web y vigilancia a la vez); timeout=30 espera al otro
    conn.execute("PRAGMA journal_mode = WAL")
    key = str(db_path.resolve())
    # el esquema se aplica una vez por proceso y base (la web abre una conexión por petición); si la base se
    # ha cambiado por otra (borrada, o restaurada de una copia antigua) no lleva la versión y se vuelve a aplicar
    if v == ESQUEMA:
        if key not in _SCHEMA_OK:
            _aplica_esquema(conn)
    else:
        # con cerrojo propio (el de los trabajos puede tenerlo quien abre): la web y la vigilancia arrancan a la vez, y la copia tiene que
        # ser de antes de que cualquiera de las dos cambie nada
        with pipeline_lock(db_path.with_name(db_path.name + ".esquema")):
            if version(conn) != ESQUEMA:
                try:
                    antes_de_actualizar(conn)
                except (OSError, sqlite3.Error) as e:
                    raise BaseInservible(_("No he podido guardar una copia de {base} antes de actualizarla ({motivo}). No se ha tocado nada.", base=db_path, motivo=e)) from e
                _aplica_esquema(conn)
    _SCHEMA_OK.add(key)


def _aplica_esquema(conn: sqlite3.Connection) -> None:
    # El esquema es todo CREATE ... IF NOT EXISTS: aplicarlo siempre añade
    # tablas nuevas (p. ej. merchant_embeddings) a bases de datos ya creadas.
    # La caché de embeddings cambió de definición (se quito la FK); es datos
    # reconstructibles, asi que se recrea sin perder nada importante.
    old = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'merchant_embeddings'"
    ).fetchone()
    if old is not None and "REFERENCES" in (old["sql"] or ""):
        conn.execute("DROP TABLE merchant_embeddings")
    schema = files("moooney.db").joinpath("schema.sql").read_text(encoding="utf-8")
    conn.executescript(schema)
    _migrate(conn)
    conn.execute(f"PRAGMA user_version = {ESQUEMA}")
    conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    """Cambios sobre tablas ya creadas (CREATE IF NOT EXISTS no añade columnas)."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(alerts)")}
    if "dedup_key" not in cols:
        conn.execute("ALTER TABLE alerts ADD COLUMN dedup_key TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_dedup ON alerts(dedup_key)"
    )
    # los que entraron antes de contar por su signo: al vaciarles otra vez el flujo, lo rellena el disparador
    if conn.execute("SELECT 1 FROM transactions WHERE flow_type IS NULL LIMIT 1").fetchone():
        conn.execute("UPDATE transactions SET flow_type = NULL WHERE flow_type IS NULL")
        flujos_sin_categoria(conn)


# ---------- imports ----------


def get_import_by_hash(conn: sqlite3.Connection, sha256: str) -> sqlite3.Row | None:
    cur = conn.execute("SELECT * FROM imports WHERE sha256 = ?", (sha256,))
    row = cur.fetchone()
    return row


def insert_import(
    conn: sqlite3.Connection,
    *,
    sha256: str,
    filename: str,
    imported_at: str,
    rows_total: int,
    rows_new: int,
    date_min: str | None,
    date_max: str | None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO imports (sha256, filename, imported_at, rows_total, rows_new, date_min, date_max)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (sha256, filename, imported_at, rows_total, rows_new, date_min, date_max),
    )
    return int(cur.lastrowid)  # sin commit: la importación entera es una transacción (ver ingest_file)


# ---------- transactions ----------


def insert_transactions(
    conn: sqlite3.Connection, rows: list[dict], import_id: int
) -> int:
    """Inserta transacciones ignorando huellas repetidas. Devuelve cuántas entraron."""
    inserted = 0
    for r in rows:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO transactions
                (fingerprint, date, value_date, concept, amount, balance, account,
                 import_id, created_at)
            VALUES (:fingerprint, :date, :value_date, :concept, :amount, :balance,
                    :account, :import_id, :created_at)
            """,
            {**r, "import_id": import_id},
        )
        inserted += cur.rowcount
    return inserted


# ---------- la categoría de un solo movimiento ----------


def clave_nota(concept: str, amount: float) -> str | None:
    """«+CLASE DE PEPE»: lo que tienen en común los Bizum con la misma nota, recibidos (+) o enviados (-). None si no lleva nota."""
    from moooney.categorize.normalize import nota_bizum

    nota = nota_bizum(concept)
    return ("+" if amount > 0 else "-") + nota if nota else None


def misma_nota(conn: sqlite3.Connection, notas: set[str]) -> dict[str, list[str]]:
    """{nota (`clave_nota`): huellas de sus movimientos}, solo de las que se piden."""
    out: dict[str, list[str]] = {}
    if notas:
        for t in conn.execute("SELECT fingerprint, concept, amount FROM transactions WHERE concept LIKE '%BIZUM%'"):
            if (nota := clave_nota(t["concept"], t["amount"])) in notas:
                out.setdefault(nota, []).append(t["fingerprint"])
    return out


def set_override(conn: sqlite3.Connection, tx_id: int, *, category: str, subcategory: str | None, flow_type: str, now: str,
                 con_su_nota: bool = False) -> int:
    """Pone la categoría a un movimiento, o a todos los Bizum con su misma nota, sin tocar su comercio. Devuelve a cuántos; 0 si no existe."""
    t = conn.execute("SELECT fingerprint, concept, amount FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if t is None:
        return 0
    nota = clave_nota(t["concept"], t["amount"]) if con_su_nota else None
    huellas = misma_nota(conn, {nota})[nota] if nota else [t["fingerprint"]]
    with conn:
        conn.executemany("INSERT OR REPLACE INTO overrides (fingerprint, category, subcategory, flow_type, note, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         [(h, category, subcategory, flow_type, nota, now) for h in huellas])
        # con tocar la fila basta: el valor lo pone el disparador (schema.sql)
        conn.executemany("UPDATE transactions SET category = category, flow_type = NULL WHERE fingerprint = ?", [(h,) for h in huellas])
    mark_card_settlements(conn)
    return len(huellas)


def clear_override(conn: sqlite3.Connection, tx_id: int) -> int:
    """El movimiento vuelve a la categoría de su comercio; si se puso a todos los de su nota, todos. Devuelve cuántos."""
    huellas = [h for h, in conn.execute(
        "SELECT o.fingerprint FROM transactions t JOIN overrides s ON s.fingerprint = t.fingerprint"
        " JOIN overrides o ON o.fingerprint = s.fingerprint OR o.note = s.note WHERE t.id = ?", (tx_id,))]
    with conn:
        conn.executemany("DELETE FROM overrides WHERE fingerprint = ?", [(h,) for h in huellas])
        conn.executemany("UPDATE transactions SET category = NULL, subcategory = NULL, flow_type = NULL, confidence = NULL WHERE fingerprint = ?",
                         [(h,) for h in huellas])
        for h in huellas:
            if fila := conn.execute("SELECT id FROM transactions WHERE fingerprint = ?", (h,)).fetchone():
                category_from_merchant(conn, fila["id"])
    mark_card_settlements(conn)
    return len(huellas)


def overrides_por_nota(conn: sqlite3.Connection) -> None:
    """Los movimientos nuevos cuya nota ya tiene categoría la toman."""
    puestas = {r["note"]: r for r in conn.execute("SELECT * FROM overrides WHERE note IS NOT NULL ORDER BY updated_at")}
    with conn:
        for nota, huellas in misma_nota(conn, set(puestas)).items():
            for h in huellas:
                if conn.execute("INSERT OR IGNORE INTO overrides SELECT ?, category, subcategory, flow_type, note, updated_at FROM overrides WHERE fingerprint = ?",
                                (h, puestas[nota]["fingerprint"])).rowcount:
                    conn.execute("UPDATE transactions SET flow_type = NULL WHERE fingerprint = ?", (h,))


# ---------- movimientos apartados (borrados o duplicados) ----------

REMOVE_REASONS = ("borrado", "duplicado")
_TX_COLS = ("fingerprint, date, value_date, concept, concept_clean, amount, balance, account, flow_type,"
            " category, subcategory, confidence, import_id, created_at")


def category_from_merchant(conn: sqlite3.Connection, tx_id: int) -> None:
    """El movimiento vuelve a la categoría de su comercio (no confirma: lo hace quien llama)."""
    conn.execute(
        """UPDATE transactions SET category = m.category, subcategory = m.subcategory,
               flow_type = m.flow_type, confidence = m.confidence
           FROM merchants m WHERE m.key = transactions.concept_clean AND transactions.id = ?""",
        (tx_id,),
    )


def remove_transaction(conn: sqlite3.Connection, tx_id: int, reason: str, *, now: str) -> bool:
    """Aparta un movimiento: deja de contar en todo, pero se guarda en transactions_removed para
    que reimportar el extracto no lo devuelva y para poder restaurarlo. False si no existe."""
    if reason not in REMOVE_REASONS:
        raise ValueError("motivo no válido")
    with conn:
        cur = conn.execute(
            f"INSERT INTO transactions_removed ({_TX_COLS}, reason, removed_at)"
            f" SELECT {_TX_COLS}, ?, ? FROM transactions WHERE id = ?",
            (reason, now, tx_id),
        )
        if cur.rowcount == 0:
            return False
        conn.execute(
            "DELETE FROM alerts WHERE transaction_id = ?"
            " OR dedup_key LIKE ? OR dedup_key LIKE ?",
            (tx_id, f"duplicate_charge|{tx_id}|%", f"duplicate_charge|%|{tx_id}"),
        )
        conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
    mark_card_settlements(conn)
    return True


def restore_transaction(conn: sqlite3.Connection, removed_id: int) -> bool:
    """Devuelve un movimiento apartado a transactions, con la categoría actual de su comercio."""
    with conn:
        cur = conn.execute(
            f"INSERT OR IGNORE INTO transactions ({_TX_COLS}) SELECT {_TX_COLS} FROM transactions_removed WHERE id = ?",
            (removed_id,),
        )
        if cur.rowcount == 0:
            return False
        conn.execute("DELETE FROM transactions_removed WHERE id = ?", (removed_id,))
        category_from_merchant(conn, int(cur.lastrowid))
    mark_card_settlements(conn)
    return True


def removed_transactions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM transactions_removed ORDER BY date DESC, id DESC").fetchall()


# ---------- merchants (memoria de claves de comercio) ----------

# Precedencia al recategorizar: user > rule > embedding > clef_web > clef > llm.
SOURCE_PRIORITY = {"user": 6, "rule": 5, "embedding": 4, "clef_web": 3, "clef": 2, "llm": 1}


def get_merchant(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM merchants WHERE key = ?", (key,)).fetchone()


def upsert_merchant(
    conn: sqlite3.Connection,
    *,
    key: str,
    category: str,
    subcategory: str,
    flow_type: str,
    source: str,
    confidence: float,
    updated_at: str,
    force: bool = False,
) -> bool:
    """Guarda la clasificación de una clave respetando la precedencia de fuentes.

    Devuelve False si una fuente de mayor rango (p. ej. user) ya la fijó. `force`
    salta la precedencia (reintentos y segunda opinión sobre claves de un modelo),
    pero nunca sobre una clave corregida por el usuario.
    """
    existing = get_merchant(conn, key)
    if existing is not None:
        prev = SOURCE_PRIORITY.get(existing["source"], 0)
        if existing["source"] == "user" and source != "user":
            return False
        if not force and prev > SOURCE_PRIORITY.get(source, 0):
            return False
    with conn:
        conn.execute(
            """
            INSERT INTO merchants (key, category, subcategory, flow_type, source, confidence, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                category = excluded.category,
                subcategory = excluded.subcategory,
                flow_type = excluded.flow_type,
                source = excluded.source,
                confidence = excluded.confidence,
                updated_at = excluded.updated_at
            """,
            (key, category, subcategory, flow_type, source, confidence, updated_at),
        )
    return True


def propagate_to_transactions(
    conn: sqlite3.Connection,
    *,
    key: str,
    category: str,
    subcategory: str,
    flow_type: str,
    confidence: float,
) -> int:
    """Aplica la categoría de una clave a todas sus transacciones. Devuelve filas."""
    with conn:
        cur = conn.execute(
            "UPDATE transactions SET category = ?, subcategory = ?, flow_type = ?, confidence = ?"
            " WHERE concept_clean = ?",
            (category, subcategory, flow_type, confidence, key),
        )
    if flow_type == "card_settlement":
        mark_card_settlements(conn)
    return cur.rowcount


# ---------- tarjeta de crédito: compras sueltas frente a la liquidación ----------

CARD_ACCOUNT_PREFIX = "tarjeta"  # cuentas de extractos de tarjeta (perfil con account: card)
COVERED_FLOW = "card_settlement_covered"


def _corte(movs: list[tuple[date, int]], cobrado: int, d: date) -> int | None:
    """Cuántos días antes de la liquidación del día `d` cortó el banco, si las compras de un mes de tarjeta, de corte a
    corte, suman al céntimo lo que cobró; None si no cuadran. El banco no dice cuándo corta: se prueban los cortes
    posibles. Una sola compra del mismo importe puede ser casualidad: hacen falta dos."""
    n, suma = [0] * 46, [0] * 46  # cuántas compras hay, y cuánto suman, de hace menos de tantos días
    for dia, c in movs[bisect_left(movs, (d - timedelta(days=44),)):bisect_left(movs, (d + timedelta(days=1),))]:
        n[(d - dia).days + 1] += 1
        suma[(d - dia).days + 1] += c
    n, suma = list(accumulate(n)), list(accumulate(suma))
    return next((fin for ini in range(25, 46) for fin in range(11) if n[ini] - n[fin] > 1 and suma[ini] - suma[fin] == cobrado), None)


def _movs_tarjeta(conn: sqlite3.Connection, account: str) -> list[list[tuple[date, int]]]:
    """Las compras de una tarjeta, por fecha, sin las apartadas y con ellas. Para saber si un cobro cuadra se prueban las dos: apartar una
    compra no cambia lo que cobró el banco, y apartar una repetida es lo que hace que cuadre."""
    quedan, apartadas = ([(date.fromisoformat(m["date"]), round(m["amount"] * 100)) for m in conn.execute(
        f"SELECT date, amount FROM {tabla} WHERE account = ? ORDER BY date", (account,))] for tabla in ("transactions", "transactions_removed"))
    return [quedan, sorted(quedan + apartadas)] if apartadas else [quedan]


def _contrato(concept: str | None) -> tuple[str, ...]:
    """Los números del concepto de una liquidación: dicen de qué tarjeta es."""
    return tuple(re.findall(r"\d{4,}", concept or ""))


def pending_card_charges(conn: sqlite3.Connection) -> list[tuple[str, str, float]]:
    """[(día previsto, tarjeta, importe negativo)]: compras ya hechas con cada tarjeta que el banco aún no ha cobrado (0 si está
    todo pagado: aun así se sabe el día del próximo cobro).
    Se parte de su última liquidación que cuadra al céntimo, que es la que dice hasta dónde está pagado, y se descuentan las
    que vinieron después: una compra apuntada tarde descuadra dos meses, pero no el total. Se espera el mismo día del mes
    siguiente a la última.

    shortcut: si ninguna liquidación cuadra con la tarjeta no se sabe qué está pagado y no se dice nada; para eso habría que
    leer la fecha de corte del extracto."""
    from moooney.analytics.periods import add_days, add_months, as_of_date

    liquidaciones = conn.execute(
        "SELECT date, amount, concept FROM transactions WHERE flow_type IN ('card_settlement', ?) AND account NOT LIKE ?"
        " ORDER BY date DESC", (COVERED_FLOW, CARD_ACCOUNT_PREFIX + "%")).fetchall()
    out = []
    for (account,) in conn.execute("SELECT DISTINCT account FROM transactions WHERE account LIKE ?",
                                   (CARD_ACCOUNT_PREFIX + "%",)).fetchall():
        for liq, movs in product(liquidaciones, _movs_tarjeta(conn, account)):
            d = date.fromisoformat(liq["date"])
            fin = _corte(movs, round(liq["amount"] * 100), d)
            if fin is None:
                continue
            suyas = [x for x in liquidaciones if x["date"] >= liq["date"] and _contrato(x["concept"]) == _contrato(liq["concept"])]
            debe = sum(c for dia, c in movs if (d - dia).days < fin) - sum(
                round(x["amount"] * 100) for x in suyas if x["date"] > liq["date"])
            if debe <= 0:
                # si ya tocaba y no ha llegado (un festivo), está al caer
                out.append((max(add_months(suyas[0]["date"], 1), add_days(as_of_date(conn), 1)), account, debe / 100))
            break
    return sorted(out)


def _cobros(conn: sqlite3.Connection) -> list[tuple[sqlite3.Row, list[sqlite3.Row], bool]]:
    """Cada cobro de tarjeta que pasa el banco, con el extracto (cuenta, primer y último día) de las tarjetas de las que puede ser
    y si las compras de una de ellas suman justo su importe.

    Su tarjeta: la cuenta «tarjeta ****NNNN» cuyos últimos dígitos aparecen en el concepto. El Santander
    pone ahí el número del contrato, no el de la tarjeta: se sabe de cuál es en cuanto un mes suma justo.
    Si el concepto lleva un número que no es de ninguna tarjeta importada, es de otra tarjeta sin extracto.
    Sin números en el concepto (o sin dígitos en las cuentas), vale cualquier extracto."""
    rangos = conn.execute(  # lo apartado también venía en el extracto: quitar su primera compra no lo acorta
        "SELECT account, MIN(date) AS lo, MAX(date) AS hi FROM (SELECT account, date, 1 AS cuenta FROM transactions"
        " UNION ALL SELECT account, date, 0 FROM transactions_removed) WHERE account LIKE ? GROUP BY account HAVING MAX(cuenta)",
        (CARD_ACCOUNT_PREFIX + "%",),
    ).fetchall()
    # una cuota dentro del extracto de la tarjeta es una compra más, no un cobro
    filas = conn.execute(
        "SELECT id, date, concept, concept_clean, amount, flow_type FROM transactions WHERE flow_type IN ('card_settlement', ?)"
        " AND account NOT LIKE ? ORDER BY date", (COVERED_FLOW, CARD_ACCOUNT_PREFIX + "%")).fetchall()
    movs = {r["account"]: _movs_tarjeta(conn, r["account"]) for r in rangos}
    cuadran: dict[int, sqlite3.Row] = {}
    contratos: dict[tuple[str, ...], sqlite3.Row] = {}
    for f in filas:
        r = next((r for r in rangos if any(_corte(
            m, round(f["amount"] * 100), date.fromisoformat(f["date"])) is not None for m in movs[r["account"]])), None)
        if r is not None:
            cuadran[f["id"]] = r
            if numeros := _contrato(f["concept"]):
                contratos[numeros] = r
    digitos = {r["account"]: re.sub(r"\D", "", r["account"])[-4:] for r in rangos}
    out = []
    for f in filas:
        numeros = _contrato(f["concept"])
        suyas = [r for r in rangos if digitos[r["account"]] and any(n.endswith(digitos[r["account"]]) for n in numeros)]
        if not suyas and numeros in contratos:
            suyas = [contratos[numeros]]
        elif not suyas and not (numeros and any(digitos.values())):
            suyas = rangos  # el concepto no dice de qué tarjeta es
        out.append((f, suyas, f["id"] in cuadran))
    return out


def cobros_sin_detalle(conn: sqlite3.Connection) -> list[tuple[str, str, set[str]]]:
    """[(día, clave, tarjetas)] de los cobros que cuentan enteros como gasto porque falta el extracto con sus compras."""
    return [(f["date"], f["concept_clean"], {r["account"] for r in suyas})
            for f, suyas, _ in _cobros(conn) if f["flow_type"] != COVERED_FLOW and suyas]


DIAS_TRASPASO = 3  # lo que tarda una transferencia entre dos bancos con un fin de semana por medio


def flujos_sin_categoria(conn: sqlite3.Connection) -> None:
    """Cómo cuenta lo que aún no tiene categoría. La base ya le ha puesto el flujo de su signo (schema.sql); aquí se corrige lo que el
    resto de movimientos deja claro que no es gasto ni ingreso, y se recalcula entero cada vez:

    - un importe que sale de una cuenta y entra igual en otra a los pocos días es un traspaso;
    - «DEVOLUCION X» resta del gasto si hay compras en X; en una tarjeta, también lo que abona el propio X;
    - lo demás que entra en una tarjeta es su pago: ni ingreso ni gasto. Restarlo dejaría la tarjeta a cero cada mes.

    shortcut: dos movimientos ajenos entre sí del mismo importe, en dos cuentas y en tres días, se toman por un traspaso; el ahorro no
    cambia, y se corrige al ponerles categoría."""
    from moooney.categorize.normalize import operation_type

    filas = conn.execute(
        "SELECT id, date, amount, account, concept, concept_clean AS k, flow_type, category FROM transactions"
        " WHERE flow_type = 'transfer_internal' OR (category IS NULL AND flow_type IN ('expense', 'income')) ORDER BY category IS NULL, date, id").fetchall()
    if not any(f["category"] is None for f in filas):
        return
    con_compras = {k for k, in conn.execute("SELECT DISTINCT concept_clean FROM transactions WHERE amount < 0 AND concept_clean IS NOT NULL")}
    quiero: dict[int, str] = {}
    entradas: dict[int, list[sqlite3.Row]] = {}
    for f in filas:
        tarjeta, base = f["account"].startswith(CARD_ACCOUNT_PREFIX), (f["k"] or "").removeprefix("DEVOLUCION ")
        devuelto = f["amount"] > 0 and base in con_compras and (tarjeta or base != f["k"])
        if f["category"] is None:
            quiero[f["id"]] = "expense" if f["amount"] < 0 or devuelto else "transfer_internal" if tarjeta else "income"
        if f["amount"] > 0 and not devuelto:
            entradas.setdefault(round(f["amount"] * 100), []).append(f)
    for f in filas:
        if f["amount"] >= 0 or operation_type(f["concept"]) in ("compra con tarjeta", "bizum"):
            continue
        dia, posibles = date.fromisoformat(f["date"]), entradas.get(round(-f["amount"] * 100), [])
        cerca = [(abs((date.fromisoformat(e["date"]) - dia).days), i) for i, e in enumerate(posibles) if e["account"] != f["account"]]
        if cerca and min(cerca)[0] <= DIAS_TRASPASO:
            for x in (f, posibles.pop(min(cerca)[1])):
                if x["category"] is None:
                    quiero[x["id"]] = "transfer_internal"
    if cambios := [(quiero[f["id"]], f["id"]) for f in filas if f["category"] is None and quiero[f["id"]] != f["flow_type"]]:
        with conn:
            conn.executemany("UPDATE transactions SET flow_type = ? WHERE id = ?", cambios)


def mark_card_settlements(conn: sqlite3.Connection) -> int:
    """Las liquidaciones de tarjeta cuyas compras ya están importadas dejan de ser gasto.

    Una liquidación del día D paga, más o menos, el mes anterior. Está cubierta si las compras de una
    tarjeta suman justo su importe, o si el extracto de SU tarjeta (ver `_cobros`) abarca desde D-30 hasta D-3: entonces
    su flujo pasa a `card_settlement_covered` (fuera de los gastos) y cuentan las compras una a una. Sin
    extracto de tarjeta para ese periodo sigue siendo `card_settlement` y cuenta como gasto,
    así que no se pierde nada. Se recalcula entera cada vez: es idempotente.
    """
    from moooney.analytics.periods import add_days

    flujos_sin_categoria(conn)
    # el mismo pago, visto desde el extracto de la tarjeta: entra en ella y no resta de lo comprado
    cambios = [(COVERED_FLOW, i) for i, in conn.execute(
        "SELECT id FROM transactions WHERE flow_type = 'card_settlement' AND amount > 0 AND account LIKE ?", (CARD_ACCOUNT_PREFIX + "%",))]
    for f, suyas, cuadra in _cobros(conn):
        desde, hasta = add_days(f["date"], -30), add_days(f["date"], -3)
        quiero = COVERED_FLOW if cuadra or any(r["lo"] <= desde and r["hi"] >= hasta for r in suyas) else "card_settlement"
        if quiero != f["flow_type"]:
            cambios.append((quiero, f["id"]))
    if cambios:
        with conn:
            conn.executemany("UPDATE transactions SET flow_type = ? WHERE id = ?", cambios)
    return len(cambios)


# ---------- enriquecimiento externo (fase 2.5) ----------


def upsert_enrichment(
    conn: sqlite3.Connection,
    *,
    key: str,
    provider: str | None,
    query: str,
    summary: str | None,
    place_types: str | None,
    url: str | None,
    helped: int | None,
    fetched_at: str,
) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO merchant_enrichment
                (key, provider, query, summary, place_types, url, helped, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                provider = excluded.provider, query = excluded.query,
                summary = excluded.summary, place_types = excluded.place_types,
                url = excluded.url, helped = excluded.helped, fetched_at = excluded.fetched_at
            """,
            (key, provider, query, summary, place_types, url, helped, fetched_at),
        )


def set_enrichment_helped(conn: sqlite3.Connection, key: str, helped: int) -> None:
    with conn:
        conn.execute("UPDATE merchant_enrichment SET helped = ? WHERE key = ?", (helped, key))


def insert_web_call(
    conn: sqlite3.Connection,
    *,
    ts: str,
    provider: str,
    query: str,
    status: str,
    payload_hash: str | None,
) -> int:
    cur = conn.execute(
        "INSERT INTO web_calls (ts, provider, query, status, payload_hash) VALUES (?, ?, ?, ?, ?)",
        (ts, provider, query, status, payload_hash),
    )
    conn.commit()
    return int(cur.lastrowid)


# ---------- llm_calls ----------


def insert_llm_call(
    conn: sqlite3.Connection,
    *,
    ts: str,
    model: str,
    purpose: str | None,
    payload_hash: str | None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO llm_calls (ts, model, purpose, input_tokens, output_tokens, payload_hash)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (ts, model, purpose, input_tokens, output_tokens, payload_hash),
    )
    conn.commit()
    return int(cur.lastrowid)


# ---------- status ----------


def accounts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Cuentas presentes, con movimientos y rango. El saldo de cada una lo da `forecast.account_balance`."""
    return conn.execute(
        """
        SELECT t.account, COUNT(*) AS n, MIN(t.date) AS first_date, MAX(t.date) AS last_date
        FROM transactions t GROUP BY t.account ORDER BY n DESC
        """
    ).fetchall()


def get_status(conn: sqlite3.Connection) -> dict:
    """Solo agregados; nunca filas individuales."""
    tx = conn.execute(
        "SELECT COUNT(*) AS n, MIN(date) AS dmin, MAX(date) AS dmax,"
        " SUM(CASE WHEN category IS NULL THEN 1 ELSE 0 END) AS sin_cat"
        " FROM transactions"
    ).fetchone()
    im = conn.execute(
        "SELECT COUNT(*) AS n, MAX(imported_at) AS last FROM imports"
    ).fetchone()
    return {
        "transactions": tx[0] or 0,
        "date_min": tx[1],
        "date_max": tx[2],
        "uncategorized": tx[3] or 0,
        "imports": im[0] or 0,
        "last_import_at": im[1],
    }

"""Consultas de solo lectura para la web. Todo SQL plano sobre la misma base que la CLI."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from moooney.analytics import duplicates as duplicates_mod
from moooney.analytics import periods
from moooney.analytics import trends as trends_mod
from moooney.analytics.metrics import COMERCIO, EXPENSE_FLOWS, itemized_since
from moooney.categorize.web_rules import normalize_text
from moooney.db import repo
from moooney.db.memoria import recuerda
from moooney.dinero import redondea
from moooney.idioma import _
from moooney.ingest.detect import list_excel_files, sha256_file
from moooney.monedas import umbral

PER_PAGE = 50
# quién puso la categoría de un movimiento y si es solo suya (`overrides`)
ORIGEN = "CASE WHEN o.fingerprint IS NULL THEN m.source ELSE 'user' END AS source, o.fingerprint IS NOT NULL AS suelto"


def months_available(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT substr(date, 1, 7) AS m FROM transactions ORDER BY m DESC"
    ).fetchall()
    return [r["m"] for r in rows]


@dataclass
class Page:
    rows: list[sqlite3.Row]
    total: int
    page: int
    per_page: int = PER_PAGE

    @property
    def pages(self) -> int:
        return max(1, -(-self.total // self.per_page))

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages


def transactions_page(
    conn: sqlite3.Connection,
    *,
    month: str | None = None,
    category: str | None = None,
    flow: str | None = None,
    key: str | None = None,
    q: str | None = None,
    account: str | None = None,
    dates: tuple[str, str] | None = None,
    page: int = 1,
    per_page: int = PER_PAGE,
) -> Page:
    sql_where, params = _transactions_where(conn, month, category, flow, key, q, account, dates)
    total = conn.execute(
        f"SELECT COUNT(*) AS n FROM transactions t {sql_where}", params
    ).fetchone()["n"]
    page = max(1, min(page, max(1, -(-total // per_page))))
    rows = conn.execute(
        f"""
        SELECT t.id, t.date, t.concept, t.concept_clean, t.amount, t.balance, t.category,
               t.subcategory, t.flow_type, t.confidence, t.account, {ORIGEN}
        FROM transactions t LEFT JOIN merchants m ON m.key = t.concept_clean LEFT JOIN overrides o ON o.fingerprint = t.fingerprint
        {sql_where}
        ORDER BY t.date DESC, t.id DESC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    return Page(rows=rows, total=int(total), page=page, per_page=per_page)


def category_series(conn: sqlite3.Connection, months: list[str]) -> dict[str, list[float]]:
    """{categoría: [gasto por mes]} para los meses indicados (en el mismo orden)."""
    if not months:
        return {}
    first, _ = periods.month_bounds(months[0])
    _, last = periods.month_bounds(months[-1])
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT substr(date, 1, 7) AS m, COALESCE(category, '(sin categoría)') AS c, -SUM(amount) AS g
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type IN ({ph})
        GROUP BY m, c
        """,
        (first, last, *EXPENSE_FLOWS),
    ).fetchall()
    idx = {m: i for i, m in enumerate(months)}
    out: dict[str, list[float]] = {}
    for r in rows:
        if r["m"] not in idx:
            continue
        out.setdefault(r["c"], [0.0] * len(months))[idx[r["m"]]] = round(float(r["g"]), 2)
    totals = {c: sum(v) for c, v in out.items()}
    return dict(sorted(out.items(), key=lambda kv: -totals[kv[0]]))


def core_share(conn: sqlite3.Connection, months: list[str]) -> dict[str, float]:
    """{categoría: parte de su gasto que es «de fondo»} en esos meses (completos y seguidos), y la del total
    en la clave "". De fondo: comercios con gasto en al menos la mitad de los meses (mínimo 3); el resto son
    compras puntuales."""
    if not months:
        return {}
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT COALESCE(category, '(sin categoría)') AS c, -SUM(amount) AS g,
               COUNT(DISTINCT CASE WHEN amount < 0 THEN substr(date, 1, 7) END) AS nm
        FROM transactions WHERE substr(date, 1, 7) IN ({",".join("?" for _ in months)}) AND flow_type IN ({ph})
        GROUP BY {COMERCIO}, c
        """,
        (*months, *EXPENSE_FLOWS),
    ).fetchall()
    need = max(3, (len(months) + 1) // 2)
    core: dict[str, float] = {}
    total: dict[str, float] = {}
    for r in rows:
        g = float(r["g"])
        for c in (r["c"], ""):
            total[c] = total.get(c, 0.0) + g
            core[c] = core.get(c, 0.0) + (g if r["nm"] >= need else 0.0)
    return {c: min(max(core[c] / t, 0.0), 1.0) for c, t in total.items() if t > 0}


@recuerda
def trends_analysis(conn: sqlite3.Connection, as_of: str, first: str | None) -> dict:
    """Tendencia y previsión (analytics/trends.py) del gasto total y de cada categoría, sobre todos los
    meses completos. Prevé los tres meses siguientes al mes en curso. Las categorías van por euros de cambio. Las que antes
    iban dentro del cobro de la tarjeta (`since`) empiezan cuando se ven sus compras una a una."""
    cur = periods.month_of(as_of)
    months = sorted(m for m in periods.full_months(conn, as_of, first) if m <= cur)
    start = periods.next_month(cur)  # el mes en curso ya tiene su previsión con lo gastado hasta hoy (forecast.py)
    ahead = [start, periods.next_month(start), periods.next_month(periods.next_month(start))]
    series = category_series(conn, months)
    since = itemized_since(conn)
    desde = {c: sum(m < since.get(c, "") for m in months) for c in series}
    rows = [t for c, xs in series.items() if (t := trends_mod.analyze(c, xs[desde[c]:], months[desde[c]:], ahead)) is not None]
    total = trends_mod.analyze(_("Gasto total"), [sum(v) for v in zip(*series.values(), strict=True)], months, ahead)
    share = core_share(conn, months[-12:])
    for t in rows:
        t.core = share.get(t.name)
    if total:
        total.core = share.get("")
    return {"total": total, "trends": sorted(rows, key=lambda t: -abs(t.change_eur)), "ahead": ahead, "n": len(months),
            "hueco": periods.meses_entre(months[-1], start) - 1 if months else 0,  # los que no se conocen enteros, entre lo pasado y lo previsto
            "since": {c: m for c, m in since.items() if desde.get(c)}}


def gasto_proximos_meses(conn: sqlite3.Connection, as_of: str, first: str | None) -> list[dict]:
    """Gasto total previsto de los tres meses siguientes, con su rango: la misma cifra que enseña Tendencias,
    para el asistente y el informe. Vacío si aún no hay meses suficientes."""
    total = trends_analysis(conn, as_of, first)["total"]
    return [{"mes": m, "gasto_previsto": redondea(v), "entre": [redondea(lo), redondea(hi)]}
            for m, v, lo, hi in (total.forecast if total else [])]


# Los comercios de la memoria y, detrás, los que aún no tienen categoría: esos solo están en los movimientos.
COMERCIOS_TODOS = """(SELECT key, category, subcategory, flow_type, source, confidence FROM merchants UNION ALL
    SELECT concept_clean, NULL, NULL, MIN(flow_type), NULL, NULL FROM transactions WHERE category IS NULL AND concept_clean IS NOT NULL
    AND concept_clean NOT IN (SELECT key FROM merchants) GROUP BY concept_clean)"""
POR_REVISAR = "(m.category IS NULL OR ((m.confidence < ? OR m.category = 'Otros') AND m.source != 'user'))"


def merchants_page(
    conn: sqlite3.Connection,
    *,
    mode: str = "all",
    q: str | None = None,
    category: str | None = None,
    threshold: float = 0.7,
    page: int = 1,
    per_page: int = PER_PAGE,
) -> Page:
    where: list[str] = []
    params: list = []
    if mode == "dudosas":
        where.append(POR_REVISAR)
        params.append(threshold)
    elif mode == "otros":
        where.append("m.category = 'Otros'")
    elif mode == "user":
        where.append("m.source = 'user'")
    if category:
        where.append("m.category = ?")
        params.append(category)
    if q:
        where.append("instr(m.key, ?)")
        params.append(normalize_text(q))
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    base = f"""
        FROM {COMERCIOS_TODOS} m LEFT JOIN transactions t ON t.concept_clean = m.key
        {sql_where}
        GROUP BY m.key
    """
    total = conn.execute(f"SELECT COUNT(*) AS n FROM (SELECT m.key {base})", params).fetchone()["n"]
    page = max(1, min(page, max(1, -(-total // per_page))))
    rows = conn.execute(
        f"""
        SELECT m.key, m.category, m.subcategory, m.flow_type, m.source, m.confidence,
               COUNT(t.id) AS n, COALESCE(SUM(t.amount), 0) AS total, MAX(t.date) AS last_date,
               e.summary AS web_summary, e.provider AS web_provider
        {base.replace(" m LEFT JOIN", " m LEFT JOIN merchant_enrichment e ON e.key = m.key LEFT JOIN", 1)}
        ORDER BY ABS(COALESCE(SUM(t.amount), 0)) DESC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    return Page(rows=rows, total=int(total), page=page, per_page=per_page)


QUEUE_MIN_TX = 2
QUEUE_MIN_EUR = 30.0


def split_queue(rows: list[sqlite3.Row]) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """(las que importan, cola larga): una clave importa si tiene ≥ 2 movimientos o ≥ 30 €."""
    importantes = [r for r in rows if r["n"] >= QUEUE_MIN_TX or abs(float(r["total"])) >= umbral(QUEUE_MIN_EUR)]
    resto = [r for r in rows if r["n"] < QUEUE_MIN_TX and abs(float(r["total"])) < umbral(QUEUE_MIN_EUR)]
    return importantes, resto


def recent_for_key(conn: sqlite3.Connection, key: str, *, limit: int = 3) -> list[sqlite3.Row]:
    """Últimos movimientos de una clave (evidencia en la cola de revisión)."""
    return conn.execute(
        "SELECT date, concept, amount FROM transactions WHERE concept_clean = ? ORDER BY date DESC, id DESC LIMIT ?",
        (key, limit),
    ).fetchall()


def merchant_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute(
        f"""
        SELECT m.key, m.category, m.subcategory, m.flow_type, m.source, m.confidence,
               COUNT(t.id) AS n, COALESCE(SUM(t.amount), 0) AS total, MAX(t.date) AS last_date,
               e.summary AS web_summary, e.provider AS web_provider
        FROM {COMERCIOS_TODOS} m
        LEFT JOIN transactions t ON t.concept_clean = m.key
        LEFT JOIN merchant_enrichment e ON e.key = m.key
        WHERE m.key = ?
        GROUP BY m.key
        """,
        (key,),
    ).fetchone()


def merchants_summary(conn: sqlite3.Connection, threshold: float = 0.7) -> dict:
    row = conn.execute(
        f"""
        SELECT COUNT(*) AS total,
               COALESCE(SUM(CASE WHEN {POR_REVISAR} THEN 1 ELSE 0 END), 0) AS dudosas,
               COALESCE(SUM(CASE WHEN category = 'Otros' THEN 1 ELSE 0 END), 0) AS otros,
               COALESCE(SUM(CASE WHEN source = 'user' THEN 1 ELSE 0 END), 0) AS user
        FROM {COMERCIOS_TODOS} m
        """,
        (threshold,),
    ).fetchone()
    by_source = conn.execute(
        "SELECT source, COUNT(*) AS n FROM merchants GROUP BY source ORDER BY n DESC"
    ).fetchall()
    return {**dict(row), "by_source": [(r["source"], r["n"]) for r in by_source]}


def frequent_categories(conn: sqlite3.Connection, *, limit: int = 6) -> list[sqlite3.Row]:
    """Categorías más usadas en la memoria de comercios (para sugerir en la cola de revisión)."""
    return conn.execute(
        "SELECT category, COUNT(*) AS n FROM merchants WHERE category IS NOT NULL AND category != 'Otros'"
        " GROUP BY category ORDER BY n DESC LIMIT ?",
        (limit,),
    ).fetchall()


def egress_stats(conn: sqlite3.Connection) -> dict:
    llm = conn.execute(
        "SELECT model, purpose, COUNT(*) AS n, COALESCE(SUM(input_tokens), 0) AS tokens,"
        " MAX(ts) AS last FROM llm_calls GROUP BY model, purpose ORDER BY n DESC"
    ).fetchall()
    web = conn.execute(
        "SELECT provider, status, COUNT(*) AS n, MAX(ts) AS last FROM web_calls"
        " GROUP BY provider, status ORDER BY provider, status"
    ).fetchall()
    return {"llm": [dict(r) for r in llm], "web": [dict(r) for r in web]}


@dataclass
class ExcelFile:
    name: str
    size_kb: int
    imported: bool
    imported_at: str | None = None
    rows_total: int | None = None
    rows_new: int | None = None
    date_min: str | None = None
    date_max: str | None = None


def excel_files(conn: sqlite3.Connection, excel_dir: Path) -> list[ExcelFile]:
    out: list[ExcelFile] = []
    if not excel_dir.exists():
        return out
    for path in list_excel_files(excel_dir):
        imp = repo.get_import_by_hash(conn, sha256_file(path))
        out.append(
            ExcelFile(
                name=path.name,
                size_kb=max(1, path.stat().st_size // 1024),
                imported=imp is not None,
                imported_at=imp["imported_at"] if imp else None,
                rows_total=imp["rows_total"] if imp else None,
                rows_new=imp["rows_new"] if imp else None,
                date_min=imp["date_min"] if imp else None,
                date_max=imp["date_max"] if imp else None,
            )
        )
    return out


def imports_history(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM imports ORDER BY imported_at DESC").fetchall()


def alerts_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT severity, COUNT(*) AS n FROM alerts WHERE acknowledged = 0 GROUP BY severity"
    ).fetchall()
    out = {"critical": 0, "warning": 0, "info": 0}
    for r in rows:
        out[r["severity"]] = int(r["n"])
    out["total"] = sum(out.values())
    return out


def _transactions_where(conn, month, category, flow, key, q, account=None, dates=None):
    """`dates` es un tramo (desde, hasta) de un trimestre, año o rango; `month`, un mes suelto."""
    where: list[str] = []
    params: list = []
    if account:
        where.append("t.account = ?")
        params.append(account)
    if dates:
        where.append("t.date BETWEEN ? AND ?")
        params += list(dates)
    elif month:
        first, last = periods.month_bounds(month)
        where.append("t.date BETWEEN ? AND ?")
        params += [first, last]
    if category:
        if category == "(sin categoría)":
            where.append("t.category IS NULL")
        else:
            where.append("t.category = ?")
            params.append(category)
    if flow:
        where.append("t.flow_type = ?")
        params.append(flow)
    if key:
        where.append("t.concept_clean = ?")
        params.append(key)
    if q:
        # el concepto va como lo escribe el banco: se compara sin tildes ni mayúsculas, igual que las claves
        conn.create_function("normaliza", 1, normalize_text, deterministic=True)
        where.append("(instr(normaliza(t.concept), ?) OR instr(t.concept_clean, ?))")
        params += [normalize_text(q)] * 2
    return (("WHERE " + " AND ".join(where)) if where else ""), params


def transactions_all(conn: sqlite3.Connection, *, month=None, category=None, flow=None, key=None,
                     q=None, account=None, dates=None, desc=False) -> list[sqlite3.Row]:
    """Todas las filas del filtro, sin paginar (para exportar y para la vista «por categoría»,
    que agrupa el conjunto entero del filtro, no por página). Cronológicas; con `desc`, como la
    tabla de movimientos."""
    sql_where, params = _transactions_where(conn, month, category, flow, key, q, account, dates)
    order = "t.date DESC, t.id DESC" if desc else "t.date, t.id"
    return conn.execute(
        f"""
        SELECT t.id, t.fingerprint, t.date, t.concept, t.concept_clean, t.amount, t.balance, t.category, t.subcategory,
               t.flow_type, t.confidence, t.account, {ORIGEN}
        FROM transactions t LEFT JOIN merchants m ON m.key = t.concept_clean LEFT JOIN overrides o ON o.fingerprint = t.fingerprint
        {sql_where}
        ORDER BY {order}
        """,
        params,
    ).fetchall()


def day_totals(conn: sqlite3.Connection, rows: list, *, month=None, category=None, flow=None, key=None, q=None,
               account=None, dates=None) -> dict[str, float]:
    """{día: ingresos menos gastos} de los días que salen en una página de `transactions_page`, enteros y con su mismo filtro. Solo los días
    con dos movimientos o más de los que cuentan: con uno repetiría su importe. Traspasos e inversión quedan fuera, como en la cabecera."""
    if not rows:
        return {}
    # los días de la página ya cumplen el filtro de fechas: su tramo lo sustituye
    sql_where, params = _transactions_where(conn, None, category, flow, key, q, account, (rows[-1]["date"], rows[0]["date"]))
    cuenta = f"CASE WHEN t.flow_type IN ({','.join('?' for _ in EXPENSE_FLOWS)}, 'income') THEN t.amount END"
    return {r["date"]: float(r["total"]) for r in conn.execute(
        f"SELECT t.date, SUM({cuenta}) AS total FROM transactions t {sql_where} GROUP BY t.date HAVING COUNT({cuenta}) > 1",
        [*EXPENSE_FLOWS, *params, *EXPENSE_FLOWS])}


def transactions_totals(conn: sqlite3.Connection, *, month=None, category=None, flow=None, key=None, q=None,
                        account=None, dates=None) -> dict:
    """Ingresos, gastos y neto de TODO el filtro (no solo de la página visible), lo que aún no tiene categoría y cuenta por su signo
    (`sin_*`), y lo que no suma por no ser ingreso ni gasto (`fuera_*`; `fuera_tarjeta`, si entre ello hay pagos de tarjeta ya contados)."""
    sql_where, params = _transactions_where(conn, month, category, flow, key, q, account, dates)
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    row = conn.execute(
        f"""
        SELECT COALESCE(SUM(CASE WHEN t.flow_type = 'income' THEN t.amount END), 0) AS income,
               COALESCE(-SUM(CASE WHEN t.flow_type IN ({ph}) THEN t.amount END), 0) AS expenses,
               COUNT(*) AS n, COUNT(CASE WHEN t.category IS NULL AND t.flow_type IN ('expense', 'income') THEN 1 END) AS sin_n,
               COALESCE(SUM(CASE WHEN t.category IS NULL AND t.flow_type IN ('expense', 'income') THEN t.amount END), 0) AS sin_total,
               COUNT(CASE WHEN t.flow_type NOT IN ('income', {ph}) THEN 1 END) AS fuera_n,
               COALESCE(SUM(CASE WHEN t.flow_type NOT IN ('income', {ph}) THEN t.amount END), 0) AS fuera_total,
               COUNT(CASE WHEN t.flow_type = 'card_settlement_covered' THEN 1 END) AS fuera_tarjeta
        FROM transactions t {sql_where}
        """,
        [*EXPENSE_FLOWS * 3, *params],
    ).fetchone()
    return {"income": float(row["income"]), "expenses": float(row["expenses"]),
            "net": float(row["income"]) - float(row["expenses"]), "n": int(row["n"]),
            "sin_n": int(row["sin_n"]), "sin_total": float(row["sin_total"]),
            "fuera_n": int(row["fuera_n"]), "fuera_total": float(row["fuera_total"]), "fuera_tarjeta": int(row["fuera_tarjeta"])}


def cambio_del_mes(conn: sqlite3.Connection, report) -> tuple[dict[str, int], str]:
    """{categoría: euros de más o de menos que en tu media} y con qué se compara («vs media»). Con el mes a medias, los mismos días de cada mes:
    diez días frente a un mes entero dirían siempre que gastas menos."""
    if not report.summary.ongoing:
        cambios = {c.category: redondea(c.delta_avg) for c in report.categories if c.delta_avg is not None}
        return cambios, _("media") if cambios else ""
    dia = periods.conocido(conn, report.as_of)  # con un extracto atrasado, solo hasta donde llegan todos
    meses = {m for c in report.categories for m in c.prev_months} if dia[:7] == report.month else set()
    if not meses:
        return {}, ""

    def hasta(m: str) -> dict[str, float]:
        fin = min(periods.month_bounds(m)[1], f"{m}-{dia[8:]}")
        return {c: sum(d.values()) for c, d in spend_by_day(conn, f"{m}-01", fin).items()}

    ahora, antes = hasta(report.month), {m: hasta(m) for m in meses}
    return ({c.category: redondea(ahora.get(c.category, 0.0) - sum(antes[m].get(c.category, 0.0) for m in c.prev_months) / len(c.prev_months))
             for c in report.categories if c.prev_months}, _("media a día {n}", n=int(dia[8:])))


def spend_by_day(conn: sqlite3.Connection, first: str, last: str) -> dict[str, dict[str, float]]:
    """{categoría: {fecha: gasto}} entre dos fechas. Una devolución resta, como en las métricas."""
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT COALESCE(category, '(sin categoría)') AS c, date AS d, -SUM(amount) AS g
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type IN ({ph})
        GROUP BY c, d
        """,
        (first, last, *EXPENSE_FLOWS),
    ).fetchall()
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        out.setdefault(r["c"], {})[r["d"]] = round(float(r["g"]), 2)
    return out


def income_sources(conn: sqlite3.Connection, first: str, last: str) -> list[dict]:
    """Ingresos entre dos fechas por categoría y subcategoría, de mayor a menor."""
    return [dict(r) for r in conn.execute(
        """
        SELECT COALESCE(category, '(sin categoría)') AS category, 
               CASE WHEN category IS NULL THEN '(sin categoría)' ELSE COALESCE(subcategory, 'sin detalle') END AS sub, SUM(amount) AS total
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type = 'income'
        GROUP BY 1, 2 HAVING ROUND(total, 2) != 0
        ORDER BY total DESC
        """,
        (first, last),
    )]


@recuerda
def duplicados_por_ver(conn: sqlite3.Connection) -> int:
    return sum(g.verdict != "normal" for g in duplicates_mod.candidates(conn))

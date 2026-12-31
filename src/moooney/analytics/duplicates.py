"""Posibles cargos duplicados: el código busca los candidatos y el modelo de decisión opina.

Candidato = dos o más movimientos de la misma cuenta, el mismo comercio y el mismo importe en
pocos días. Si cada uno tiene su propio saldo en el extracto son apuntes distintos del banco y no
se señalan. La mayoría son repeticiones normales (el café de cada mañana), así que cada grupo
se le pregunta al decider qué clase de pago es, con lo mínimo: clave de comercio, tipo de operación, importe, días
de separación y lo habitual que es ese comercio. Nunca van el concepto original, nombres,
saldos ni la cuenta.
El veredicto se guarda en `duplicate_reviews`; el usuario puede descartar un grupo a mano.
Nada se borra solo: apartar un movimiento es siempre un clic del usuario.
"""

import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date

from moooney.categorize.normalize import PEAJE, operation_type
from moooney.llm.anonymize import AnonymizeError
from moooney.llm.client import LLMError
from moooney.llm.decide import Decider
from moooney.llm.tapados import tapada
from moooney.monedas import actual

WINDOW_DAYS = 3
# Al modelo se le pregunta qué clase de pago es (lo que el código no sabe); el veredicto lo
# pone `verdict_for`. Preguntarle directamente «¿es un duplicado?» daba «sí» casi siempre.
QUESTION = {
    "tipo": {
        "type": "choice",
        "instructions": "¿Que clase de pago es este comercio?",
        "criteria": {
            "periodico": "Pago que se cobra una sola vez por periodo: recibo domiciliado, suscripcion, cuota,"
                         " seguro, alquiler, impuesto",
            "cotidiano": "Compra que es normal repetir varias veces por semana, incluso el mismo dia: cafe, bar,"
                         " panaderia, supermercado, restaurante, transporte, peaje, aparcamiento, gasolina, maquinas",
            "personas": "Dinero entre personas: bizum o transferencia enviada o recibida",
            "ocasional": "Compra que se hace de tarde en tarde: muebles, electronica, ropa, viajes, reparaciones",
        },
    }
}


def verdict_for(tipo: str, span_days: int) -> str | None:
    """Veredicto a partir de la clase de pago y de si los movimientos son del mismo día."""
    if tipo == "periodico":
        return "duplicado"
    if tipo in ("cotidiano", "personas"):
        return "normal"
    if tipo == "ocasional":
        return "duplicado" if span_days == 0 else "dudoso"
    return None


@dataclass
class Group:
    ids: list[int]
    key: str
    amount: float
    rows: list[sqlite3.Row]
    span_days: int
    verdict: str | None = None      # duplicado | normal | dudoso | None (sin revisar)
    confidence: float | None = None
    source: str | None = None       # clef | user
    state: str = field(default="", repr=False)

    @property
    def gid(self) -> str:
        return ",".join(str(i) for i in self.ids)


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _state(conn: sqlite3.Connection, g: Group) -> str:
    """Lo único que ve el modelo de un grupo. Sin concepto original, nombres, saldos ni cuenta."""
    tot = conn.execute(
        "SELECT COUNT(*) AS n, MIN(date) AS a, MAX(date) AS b, SUM(ROUND(amount, 2) = ROUND(?, 2)) AS iguales"
        " FROM transactions WHERE concept_clean = ?", (g.amount, g.key)).fetchone()
    meses = max(1.0, _days(tot["a"], tot["b"]) / 30.4)
    rec = conn.execute("SELECT period_days FROM recurring WHERE key = ? AND active = 1", (g.key,)).fetchone()
    op = operation_type(g.rows[0]["concept"])
    return describe(tapada(g.key, op), op, len(g.ids), g.amount, g.span_days,
                    tot["n"], tot["n"] / meses, tot["iguales"], rec["period_days"] if rec else None)


def describe(key: str, op: str | None, n: int, amount: float, span_days: int,
             total: int, per_month: float, same_amount: int, period_days: int | None) -> str:
    """El texto del grupo. Primero lo habitual que es el comercio, luego los movimientos a juzgar."""
    cuando = "el mismo dia" if span_days == 0 else f"en dias distintos, {span_days} dias entre el primero y el ultimo"
    return (
        f"Comercio: {key}."
        + (f" Tipo de operacion: {op}." if op else "")
        + f" Aparece {total} veces en total, unas {per_month:.1f} al mes; {same_amount} de ellas con este mismo importe."
        + (f" Es un pago recurrente cada {period_days} dias." if period_days else " No es un pago recurrente detectado.")
        + f" Hay {n} {'cargos' if amount < 0 else 'abonos'} de {abs(amount):.{actual().decimales}f} {actual().codigo} {cuando}."
    )


def candidates(conn: sqlite3.Connection) -> list[Group]:
    """Grupos de movimientos iguales (cuenta, comercio, importe) separados por WINDOW_DAYS o menos,
    con el veredicto guardado si lo hay. Los más recientes primero."""
    rows = conn.execute(
        "SELECT id, date, concept, concept_clean, amount, balance, account FROM transactions"
        " WHERE amount != 0 AND concept_clean IS NOT NULL AND concept_clean <> ?"
        " ORDER BY account, concept_clean, ROUND(amount, 2), date, id", (PEAJE,)
    ).fetchall()
    groups: list[Group] = []
    run: list[sqlite3.Row] = []
    devueltos: dict[tuple, list[str]] = {}
    for r in rows:
        if r["concept_clean"].startswith("DEVOLUCION "):
            devueltos.setdefault((r["account"], r["concept_clean"][11:], round(-r["amount"], 2)), []).append(r["date"])

    def anulados() -> int:
        """Cuántos cargos del grupo devolvió el banco: cobrar, anular y volver a cobrar no es cobrar dos veces."""
        fechas = devueltos.get((run[0]["account"], run[0]["concept_clean"], round(run[0]["amount"], 2)), [])
        return sum(_days(run[0]["date"], d) >= 0 and _days(run[-1]["date"], d) <= WINDOW_DAYS for d in fechas)

    def del_banco() -> bool:
        """Un saldo distinto en cada uno: el banco los apuntó por separado y apartar uno descuadraría la cuenta."""
        saldos = {r["balance"] for r in run}
        return None not in saldos and len(saldos) == len(run)

    def close() -> None:
        if len(run) > 1 and not del_banco() and len(run) - anulados() > 1:
            groups.append(Group(ids=[int(r["id"]) for r in run], key=run[0]["concept_clean"],
                                amount=float(run[0]["amount"]), rows=list(run),
                                span_days=_days(run[0]["date"], run[-1]["date"])))

    for r in rows:
        same = run and (r["account"], r["concept_clean"], round(r["amount"], 2)) == (
            run[-1]["account"], run[-1]["concept_clean"], round(run[-1]["amount"], 2))
        if same and _days(run[-1]["date"], r["date"]) <= WINDOW_DAYS:
            run.append(r)
        else:
            close()
            run = [r]
    close()
    reviews = {r["ids"]: r for r in conn.execute("SELECT * FROM duplicate_reviews")}
    for g in groups:
        rv = reviews.get(g.gid)
        if rv is not None:
            g.verdict, g.confidence, g.source = rv["verdict"], rv["confidence"], rv["source"]
    groups.sort(key=lambda g: (g.rows[-1]["date"], g.ids[-1]), reverse=True)
    return groups


def _save(conn: sqlite3.Connection, gid: str, verdict: str, confidence: float | None, source: str, now: str) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO duplicate_reviews (ids, verdict, confidence, source, created_at)"
            " VALUES (?, ?, ?, ?, ?)", (gid, verdict, confidence, source, now))


def dismiss(conn: sqlite3.Connection, gid: str, *, now: str) -> bool:
    """El usuario dice que ese grupo no es un duplicado. False si el grupo ya no existe."""
    if gid not in {g.gid for g in candidates(conn)}:
        return False
    _save(conn, gid, "normal", 1.0, "user", now)
    return True


def review(conn: sqlite3.Connection, decider: Decider, *, now: str, max_workers: int = 8,
           on_progress: Callable[[str], None] | None = None) -> tuple[int, int, int]:
    """Pregunta al decider por los grupos sin veredicto. Devuelve (preguntados, duplicados, fallidos)."""
    pend = [g for g in candidates(conn) if g.verdict is None]
    for g in pend:
        g.state = _state(conn, g)
    if not pend:
        return 0, 0, 0
    dup = failed = 0
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(pend)))) as pool:
        futures = {pool.submit(decider.decide, g.state, QUESTION): g for g in pend}
        for future, g in futures.items():
            try:
                a = future.result().get("tipo")
            except (LLMError, AnonymizeError, ValueError):
                a = None
            v = verdict_for(a.choice, g.span_days) if a else None
            if v is None:
                failed += 1
                continue
            if conn.execute("SELECT 1 FROM duplicate_reviews WHERE ids = ? AND source = 'user'", (g.gid,)).fetchone():
                continue  # el usuario lo decidió mientras se preguntaba al modelo: manda lo suyo
            _save(conn, g.gid, v, a.confidence, "clef", now)
            dup += v == "duplicado"
            if on_progress:
                on_progress(f"{g.key}: {v}")
    return len(pend), dup, failed

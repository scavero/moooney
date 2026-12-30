"""Recibos que suben de precio. Determinista, sin modelos.

Dos casos, porque un recibo fijo y uno variable suben de forma distinta:

- **Escalón** (`step`): cuota fija que cambia de precio y se queda ahí, como una suscripción
  que pasa de 12,99 € a 15,99 €. Se busca el último cambio: los cargos desde el final que
  repiten el mismo importe (±2 %) son el precio nuevo, y antes debe haber al menos dos cargos
  iguales entre sí con el precio viejo. Así un recibo variable no da escalones falsos y la
  subida se sigue viendo aunque la media ya se haya puesto al día. Entre el precio viejo y el
  nuevo puede haber un ajuste de céntimos o un cargo suelto (el del mes del cambio, a medias).
- **Tendencia** (`trend`): recibo variable, como la luz, cuyos tres últimos cargos están los tres
  bastante por encima de la media de los anteriores (hasta doce) y de los mismos del año pasado:
  ni un cargo raro, ni un importe que va y viene, ni la calefacción de cada invierno son subidas.

El coste se da al año (`delta_year`), que es como se decide si merece la pena hacer algo.
"""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass

from moooney.analytics import periods
from moooney.analytics.recurring import al_anio, serie
from moooney.monedas import umbral

SAME_PRICE = 0.02  # dos cargos tienen el mismo precio si difieren menos de un 2 %
STEP_MIN_PCT = 0.03  # subida mínima de un escalón
STEP_MIN_EUROS = 0.50
STEP_MIN_BEFORE = 2  # cargos iguales con el precio viejo
STEP_MAX_DAYS = 365  # pasado un año, el precio nuevo es el de siempre y ya no es una subida que mirar
MAX_JUMP = 6  # un cargo tantas veces mayor que el anterior es el pago de un año entero, no el mismo recibo más caro
TREND_RECENT = 3
TREND_BASE_MIN = 4
TREND_BASE_MAX = 12
TREND_MIN_PCT = 0.15
TREND_MIN_EUROS = 5.0
TREND_MAX_PERIOD = 66  # mensual o bimestral: con periodos más largos no hay serie suficiente


@dataclass
class PriceChange:
    key: str
    kind: str  # "step" | "trend"
    category: str | None
    period_label: str
    period_days: int
    old: float  # euros por cargo, en positivo
    new: float
    since: str  # fecha del primer cargo con el precio nuevo (o del primero de los recientes)
    n_since: int

    @property
    def pct(self) -> float:
        return (self.new / self.old - 1) * 100

    @property
    def delta_year(self) -> float:
        """Euros más al año al nuevo precio."""
        return al_anio(self.new - self.old, self.period_label, self.period_days)


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= SAME_PRICE * max(a, b)


def find_step(amounts: list[float]) -> tuple[float, float, int] | None:
    """(precio viejo, precio nuevo, índice del primer cargo nuevo) o None. Importes en positivo."""
    if len(amounts) < STEP_MIN_BEFORE + 1:
        return None

    def inicio(j: int) -> int:
        """El primero de los cargos seguidos con el mismo precio que el de `j`."""
        i = j
        while i > 0 and _same(amounts[i - 1], amounts[j]):
            i -= 1
        return i

    new = amounts[-1]
    j = inicio(len(amounts) - 1)
    suelto = len(amounts) - j < 2  # con un solo cargo al precio nuevo, no se perdona ninguno en medio
    while j > 0:
        old, i = amounts[j - 1], inicio(j - 1)
        if old >= new:
            return None  # ya costaba eso o más
        if j - i < STEP_MIN_BEFORE:
            if suelto:
                return None  # el precio viejo no era estable: es un recibo variable
            suelto = True
        elif new >= old * (1 + STEP_MIN_PCT) and new - old >= umbral(STEP_MIN_EUROS):
            return old, new, j
        j = i
    return None  # siempre el mismo precio


def find_trend(amounts: list[float], per_year: int = 12) -> tuple[float, float] | None:
    """(media anterior, mediana reciente) si los últimos cargos, todos, son claramente mayores. `per_year`, cargos al año."""
    recent = amounts[-TREND_RECENT:]
    base = amounts[:-TREND_RECENT][-TREND_BASE_MAX:]
    if len(recent) < TREND_RECENT or len(base) < TREND_BASE_MIN:
        return None
    old = statistics.mean(base)
    hace_un_anio = amounts[:-per_year][-TREND_RECENT:]
    new = statistics.median(recent)

    def sube(x: float, normal: float) -> bool:
        return x >= max(normal * (1 + TREND_MIN_PCT), normal + umbral(TREND_MIN_EUROS))

    if old <= 0 or not sube(min(recent), old) or (len(hace_un_anio) == TREND_RECENT and not sube(new, statistics.mean(hace_un_anio))):
        return None
    return old, new


def detect_price_changes(conn: sqlite3.Connection) -> list[PriceChange]:
    """Subidas de los recurrentes de gasto activos, de la que más cuesta al año a la que menos."""
    out: list[PriceChange] = []
    hace_un_anio = periods.add_days(periods.as_of_date(conn) or "9999-12-31", -STEP_MAX_DAYS)
    # solo gastos: la liquidación de la tarjeta sube o baja con lo que compras, no es un precio
    for r in conn.execute("SELECT * FROM recurring WHERE active = 1 AND flow_type = 'expense'"):
        dates, importes, _ = serie(conn.execute(
            "SELECT date, amount, concept FROM transactions WHERE concept_clean = ? AND amount < 0 ORDER BY date",
            (r["key"],)).fetchall())
        amounts = [-a for a in importes]
        if len(amounts) > 1 and amounts[-1] >= MAX_JUMP * amounts[-2]:
            continue
        base = dict(key=r["key"], category=r["category"], period_label=r["period_label"],
                    period_days=int(r["period_days"]))
        step = find_step(amounts)
        if step is not None:
            old, new, j = step
            if dates[j] >= hace_un_anio:
                out.append(PriceChange(kind="step", old=old, new=new, since=dates[j], n_since=len(amounts) - j, **base))
            continue
        # sin escalón claro, la tendencia: también sirve para un recibo casi fijo que va subiendo poco a poco
        if int(r["period_days"]) <= TREND_MAX_PERIOD:
            trend = find_trend(amounts, round(365 / int(r["period_days"])))
            if trend is not None:
                old, new = trend
                out.append(PriceChange(kind="trend", old=old, new=new, since=dates[-TREND_RECENT],
                                       n_since=TREND_RECENT, **base))
    out.sort(key=lambda p: p.delta_year, reverse=True)
    return out

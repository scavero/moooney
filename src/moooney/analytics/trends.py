"""Tendencia, estacionalidad y previsión con banda de una serie mensual de gasto.

Todo determinista y reproducible, sobre meses completos:

- Tendencia: con 24 meses, los 12 últimos frente a los 12 anteriores (inmune a la
  estacionalidad). Con menos, 3 frente a 3 y se marca como provisional.
- Estacionalidad: meses naturales que quedan claramente por encima de la media
  (solo con dos años, que es cuando un pico se ha repetido). La media es la de los doce
  meses naturales: con 25 meses, el que sale tres veces no pesa más.
- Previsión: tres métodos sencillos compiten prediciendo los últimos meses ya
  conocidos (backtest: 6, o 12 si hay más de dos años); gana el que menos se equivoca (RMSE: castiga los fallos
  grandes, como la banda). La banda sale de sus errores a cada distancia (a un mes, a dos, a tres), no de suponer
  cómo crecen. `test_el_rango_acierta_ocho_de_cada_diez` lo comprueba con miles de series inventadas. Tras un
  escalón, los métodos ven la serie en su nivel actual (`_al_nivel`), y el backtest hace lo mismo con lo que se sabía cada mes.
- Escalón: los últimos 3-12 meses quedan todos por encima (o todos por debajo) de
  los 6 anteriores, y también del mismo tramo del año pasado: si no, es la temporada.
  Mes raro: uno de los 6 últimos muy por encima de lo normal.
- De fondo: qué parte del gasto va a comercios a los que se vuelve casi todos los
  meses (lo calcula `web/queries.core_share`; aquí solo se guarda y se cuenta).

Con dos años de datos mensuales un modelo más complejo aprendería ruido; estos
se pueden explicar en una frase y dicen cuánto fallan.
"""

from dataclasses import dataclass, field
from statistics import fmean as mean
from statistics import median

from moooney import idioma
from moooney.analytics.periods import meses_entre
from moooney.categorize.taxonomy import con_tildes, nombre_categoria
from moooney.dinero import MAX_PCT, eur, redondea
from moooney.idioma import _, mes_y_anio, por_ciento
from moooney.monedas import umbral

MIN_MONTHS = 6     # con menos meses completos no se dice nada
BACKTEST = 6       # meses que se predicen para medir el error; con dos años de datos, un año entero: si no, los picos quedan fuera
T80 = {3: 1.64, 4: 1.53, 5: 1.48, 6: 1.44, 12: 1.36}  # t de Student del 80 % según cuántos errores se han medido: con pocos, más margen
STEP_MIN_PCT, STEP_MIN_EUR = 0.20, 15.0   # un escalón más pequeño no se cuenta
ODD_MIN_PCT, ODD_MIN_EUR = 0.30, 30.0     # ni un mes raro
SIN_CATEGORIA = "(sin categoría)"


@dataclass
class Trend:
    name: str
    n: int                                   # meses completos usados
    level: float                             # media de los meses que se comparan: los 12 últimos, o los 3 si es provisional
    change: float | None                     # variación relativa; None si no había gasto antes
    change_eur: float                        # euros al mes de diferencia
    yearly: bool                             # True: 12 meses frente a 12; False: 3 frente a 3 (provisional)
    peaks: list[tuple[int, float]]           # (mes natural 1-12, cuánto supera la media: 0.3 = +30 %)
    model: str                               # método que ganó el backtest
    error: float | None                      # error relativo del backtest (0.15 = se va un 15 %)
    forecast: list[tuple[str, float, float, float]]   # (mes, previsto, bajo, alto)
    step: tuple[str, float, float] | None = None      # (desde qué mes, media de antes, media de ahora)
    odd: tuple[str, float] | None = None              # (mes raro más reciente, euros sobre lo normal)
    core: float | None = None                         # parte del gasto que es de fondo (0-1)
    vuelve: int = 0                                   # meses seguidos que estuvo sin gasto antes de volver a tenerlo
    serie: list[float] = field(default_factory=list)  # hasta 24 meses, para dibujarlos: los que se comparan

    @property
    def estable(self) -> bool:
        """Ni sube ni baja: menos de 5 € al mes o de un 10 %, o sin gasto ni antes ni ahora (solo devoluciones)."""
        return abs(self.change_eur) < umbral(5) or (self.change is None and self.level <= 0) or (self.change is not None and abs(self.change) < 0.10)


def level_shift(xs: list[float], months: list[str]) -> tuple[str, float, float] | None:
    """Cambio de escalón sostenido: los últimos k meses (de 3 a 12) quedan todos por encima, o todos por debajo, de cada uno de
    los 6 anteriores. Que no se pisen es lo que lo distingue de un par de meses caros. Si valen varios tramos, el que mejor
    separa los dos niveles: tras dos escalones seguidos, el último. Y si el mismo tramo del año anterior ya estaba en este nivel
    es la temporada (un final de año caro), no un escalón."""
    def salto(a: float, b: float) -> float:
        return a - b if abs(a - b) >= max(STEP_MIN_PCT * b, umbral(STEP_MIN_EUR)) else 0.0

    mejor: tuple[float, int, float, float] | None = None
    for k in range(3, 13):  # hasta un año: más atrás ya lo recoge la comparación de 12 meses frente a 12
        before, after = xs[-k - 6:-k], xs[-k:]
        if len(before) < 3:
            break
        a, b = mean(after), mean(before)
        if not (min(after) > max(before) or max(after) < min(before)) or not salto(a, b):
            continue
        error = (sum((x - b) ** 2 for x in before) + sum((x - a) ** 2 for x in after)) / (len(before) + k)
        if mejor is None or error < mejor[0]:
            mejor = error, k, b, a
    if mejor is None:
        return None
    _, k, b, a = mejor
    if len(xs) >= k + 12 and salto(a, mean(xs[-k - 12:-12])) * (a - b) <= 0:
        return None
    return months[-k], b, a


def _al_nivel(xs: list[float], months: list[str]) -> tuple[list[float], list[str]]:
    """La serie, y sus meses, al nivel de ahora: si hay escalón, los meses anteriores se llevan al nuevo nivel en la misma
    proporción (así conservan su temporada). Si en uno de los dos casi no hay gasto, o es devuelto, no hay proporción que valga: solo
    cuentan los de después."""
    step = level_shift(xs, months)
    if step is None:
        return xs, months
    desde, antes, ahora = step
    pos = months.index(desde)
    if antes * 3 < ahora or antes <= 0 or ahora <= 0:
        return xs[pos:], months[pos:]
    return [x * ahora / antes for x in xs[:pos]] + xs[pos:], months


def _por_mes_natural(xs: list[float], months: list[str]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for x, m in zip(xs, months, strict=True):
        out.setdefault(m[5:7], []).append(x)
    return out


# Los tres métodos reciben la serie ya al nivel de ahora (`_al_nivel`).
def _media_n(xs: list[float], months: list[str], target: str) -> float:
    """Media de los 3 últimos meses."""
    return mean(xs[-3:])


def _suavizado_n(xs: list[float], months: list[str], target: str, alpha: float = 0.3) -> float:
    """Suavizado exponencial."""
    level = xs[0]
    for x in xs[1:]:
        level = alpha * x + (1 - alpha) * level
    return level


def _estacional(xs: list[float], months: list[str], target: str) -> float | None:
    """Nivel del último año por el índice del mes natural, encogido hacia 1 cuanto menos se ha visto. Con menos de 13 meses
    ninguno se ha repetido; en la previsión compite desde los 19, porque el backtest lo prueba en los 6 últimos (o, desde los 25, en los 12)."""
    por_mes = _por_mes_natural(xs, months)
    base = mean(mean(v) for v in por_mes.values())
    same = por_mes.get(target[5:7])
    if len(xs) < 13 or not same or base <= 0:
        return None
    k = len(same)
    return mean(xs[-12:]) * (1 + (mean(same) / base - 1) * k / (k + 1))


MODELS = {"media de 3 meses": _media_n, "suavizado exponencial": _suavizado_n, "patrón del año": _estacional}


def _fallos(fn, xs: list[float], months: list[str], h: int = 1) -> list[float]:
    """En cuánto se equivoca al predecir cada uno de los últimos meses con lo que se sabía `h` meses antes, escalón incluido.
    Vacía si con tan poca historia no sabe predecir alguno."""
    fallos = []
    for t in range(max(len(xs) - (12 if len(xs) >= 25 else BACKTEST), 2 + h), len(xs)):
        sabido = t - h + 1
        p = fn(*_al_nivel(xs[:sabido], months[:sabido]), months[t])
        if p is None:
            return []
        fallos.append(xs[t] - p)
    return fallos


def _rmse(fallos: list[float]) -> float:
    return mean(e * e for e in fallos) ** 0.5


def odd_month(xs: list[float], months: list[str], skip: set[int]) -> tuple[str, float] | None:
    """El mes más reciente de los 6 últimos muy por encima de lo normal en el último año: mediana + 3 σ robusta
    (1,4826·MAD), y al menos un 30 % y 30 €. Con toda la historia, un gasto que empezó hace poco tenía 0 € como normal.
    `skip` son los meses naturales con pico de temporada: esos ya se esperan. Y si otros dos meses del año se le acercan
    (un gasto trimestral, con 0 € de mediana), tampoco es raro."""
    year = xs[-12:]
    med = median(year)
    sigma = 1.4826 * median(abs(x - med) for x in year)
    raro = med + max(3 * sigma, ODD_MIN_PCT * med, umbral(ODD_MIN_EUR))
    for x, m in list(zip(xs, months, strict=True))[:-7:-1]:
        if x > raro and int(m[5:7]) not in skip and sum(y >= 0.75 * x for y in year) < 3:
            return m, x - med
    return None


def _parado(xs: list[float], k: int) -> int:
    """Meses seguidos sin gasto justo antes del primero de los `k` últimos que lo tiene."""
    i = next(j for j in range(len(xs) - k, len(xs)) if xs[j] > 0)
    return next((n for n, x in enumerate(reversed(xs[:i])) if x > 0), i)


def analyze(name: str, xs: list[float], months: list[str], ahead: list[str]) -> Trend | None:
    """`xs` es el gasto de los meses completos `months` (en orden); `ahead`, los meses a prever."""
    n = len(xs)
    if n < MIN_MONTHS or sum(xs) <= 0:
        return None
    yearly = n >= 24
    a, b = (mean(xs[-12:]), mean(xs[-24:-12])) if yearly else (mean(xs[-3:]), mean(xs[-6:-3]))
    step = level_shift(xs, months)
    ys, ms = _al_nivel(xs, months)
    # los picos se buscan con el escalón descontado: si no, los meses tras el salto parecen temporada
    por_mes = _por_mes_natural(ys, ms)
    base = mean(mean(v) for v in por_mes.values())
    # un pico de temporada se repite: todos los años por encima de lo normal, no uno solo muy alto
    peaks = sorted(((int(cal), mean(v) / base - 1) for cal, v in por_mes.items()
                    if yearly and base > 0 and len(v) >= 2 and mean(v) >= 1.25 * base and mean(v) - base >= umbral(20) and min(v) >= 1.1 * base),
                   key=lambda p: -p[1])
    # solo compite el método que sabe prever esos meses: tras un salto desde casi nada, el del año se queda sin historia
    fallos = {k: f for k, fn in MODELS.items() if all(fn(ys, ms, m) is not None for m in ahead) and (f := _fallos(fn, xs, months))}
    model = min(fallos, key=lambda k: _rmse(fallos[k]))
    medidos = len(fallos[model])
    real = sum(xs[-medidos:])
    forecast, rmse = [], _rmse(fallos[model])
    for m in ahead:
        p = max(MODELS[model](ys, ms, m), 0.0)
        if f := _fallos(MODELS[model], xs, months, meses_entre(months[-1], m)):  # el mes en curso no se conoce: el siguiente está a dos
            rmse = max(rmse, _rmse(f))  # más lejos nunca se sabe más: la banda no se estrecha
        banda = T80[medidos] * rmse
        forecast.append((m, p, max(p - banda, 0.0), p + banda))
    return Trend(name=name, n=n, level=a, change=(a - b) / b if b > 0 else None, change_eur=a - b,
                 yearly=yearly, peaks=peaks[:2], model=model, forecast=forecast,
                 error=sum(map(abs, fallos[model])) / real if real > 0 else None, step=step,
                 # tras un escalón los meses nuevos son lo normal de ahora, no meses raros; en un gasto nuevo aún no hay normal
                 odd=None if step or b <= 0 else odd_month(xs, months, {c for c, _ in peaks}),
                 vuelve=_parado(xs, 12 if yearly else 3) if b <= 0 < a and sum(xs[:-24 if yearly else -6]) > 0 else 0, serie=xs[-24:])


def nombre_mes(m: str) -> str:
    """«2026-10» → «octubre de 2026»."""
    return mes_y_anio(m, de=True)


def describe(t: Trend) -> str:
    """Una frase con lo que le pasa a la serie, para la página y para el modelo."""
    parts = []
    if t.change is None:
        parts.append(_("sin gasto en los últimos {n} meses", n=24 if t.yearly else 6) if not t.change_eur
                     else _("sin gasto en los últimos {n} meses", n=12 if t.yearly else 3) if t.level <= 0
                     else _("vuelve a haber gasto después de {n} meses sin él", n=t.vuelve) if t.vuelve
                     else _("gasto nuevo, sin periodo anterior con el que comparar"))
    elif t.estable:
        if not t.step:  # «estable; subió de escalón en julio» se contradice
            parts.append(_("estable"))
    else:
        datos = {"plazo": _("en un año") if t.yearly else _("en 3 meses (provisional)"), "pct": por_ciento(abs(t.change) * 100),
                 "importe": ("+" if t.change_eur > 0 else "") + eur(t.change_eur)}
        if -100 <= t.change * 100 < MAX_PCT:
            parts.append(_("sube un {pct} {plazo}, {importe} al mes", **datos) if t.change > 0 else _("baja un {pct} {plazo}, {importe} al mes", **datos))
        else:
            parts.append(_("sube {plazo}, {importe} al mes", **datos) if t.change > 0 else _("baja {plazo}, {importe} al mes", **datos))
    if t.peaks:
        parts.append(_("pico en {meses}", meses=_(" y ").join(f"{idioma.nombre_mes(c)} (+{por_ciento(p * 100)})" for c, p in t.peaks)))
    if t.step and (t.change is not None or redondea(t.step[1])):  # «gasto nuevo» ya dice que antes eran 0 €
        datos = {"mes": nombre_mes(t.step[0]), "antes": eur(t.step[1]), "ahora": eur(t.step[2])}
        parts.append(_("subió de escalón en {mes}: de {antes} a {ahora} al mes", **datos) if t.step[2] > t.step[1]
                     else _("bajó de escalón en {mes}: de {antes} a {ahora} al mes", **datos))
    if t.odd:
        parts.append(_("{mes} fue un mes raro: {importe} por encima de lo normal", mes=nombre_mes(t.odd[0]), importe=eur(t.odd[1])))
    return "; ".join(parts)


def con_categoria(trends: list[Trend]) -> list[Trend]:
    """Lo que está sin categoría cuenta en el total, pero no es un gasto del que se pueda decir que sube o que hay que mirarlo."""
    return [t for t in trends if t.name != SIN_CATEGORIA]


def cambian(trends: list[Trend]) -> list[Trend]:
    """Las que no están estables, en el orden que traen (queries.trends_analysis: por euros de cambio)."""
    return [t for t in con_categoria(trends) if not t.estable]


def frase_ahorro(track: dict) -> str:
    """Lo ahorrado y lo aportado a inversión desde el primer dato y en el último año (`track`: forecast.savings_track), hasta el
    último mes completo: a mitad de mes falta la nómina y parece que no se ahorra. Vacía si no hay ninguno. La escribe la app:
    el modelo mezclaba las cifras al compararlas."""
    meses = [m for m in track["months"] if m <= track["completo"]]
    if not meses:
        return ""
    ahorrado, invertido, cuenta = (track[k][:len(meses)] for k in ("ahorrado", "invertido", "cuenta"))

    def anio(serie: list[float], bien: str, mal: str) -> str:
        if len(serie) <= 12:
            return ""
        v = redondea(serie[-1] - serie[-13])
        return (bien if v >= 0 else mal).format(importe=eur(abs(v)))

    total, inv, resto = redondea(ahorrado[-1]), redondea(invertido[-1]), redondea(cuenta[-1])
    datos = {"hasta": nombre_mes(meses[-1]), "importe": eur(abs(total)), "desde": nombre_mes(meses[0])}
    out = [(_("Hasta {hasta}, último mes completo, has ahorrado {importe} desde {desde}", **datos) if total >= 0
            else _("Hasta {hasta}, último mes completo, has gastado {importe} más de lo que has ingresado desde {desde}", **datos))
           + anio(ahorrado, _("; en los últimos 12 meses, {importe} ahorrados"), _("; en los últimos 12 meses, {importe} gastados de más"))]
    if any(redondea(x) for x in invertido):
        out.append((_("En ese tiempo has aportado {importe} a inversión", importe=eur(inv)) if inv >= 0
                    else _("En ese tiempo has sacado de inversión {importe} más de lo que has aportado", importe=eur(-inv)))
                   + anio(invertido, _("; en los últimos 12 meses, {importe} aportados"), _("; en los últimos 12 meses, {importe} sacados")))
    if resto < 0 and total >= 0:
        out.append(_("Entre inversión y ahorro aparte has apartado {importe} más de lo que has ahorrado", importe=eur(-resto)))
    return ". ".join(out) + "."


def frases(total: Trend, trends: list[Trend]) -> dict[str, list[str]]:
    """La lectura de las tendencias: cada frase, con sus cifras puestas. `trends`, por euros de cambio."""
    def cambio(t: Trend) -> str:
        error = t.error or 0 if t.change is not None else 0  # de un gasto nuevo, el error es el de cuando no existía
        return f"**{nombre_categoria(t.name)}**: {describe(t)}." + (
            _(" Es tan irregular que no se puede prever.") if error >= 1
            else _(" Es un gasto muy irregular: al preverlo, el error habitual es del {pct}.", pct=por_ciento(error * 100)) if error > 0.30 else "")

    trends = con_categoria(trends)
    cambian = [t for t in trends if t.step or not t.estable][:4]
    meses = {int(m[5:7]) for m, *_ in total.forecast}
    picos = [_("**{categoría}**: suele tener pico en {mes}, un {pct} por encima de su media.", categoría=nombre_categoria(t.name), mes=idioma.nombre_mes(c), pct=por_ciento(p * 100))
             for t in trends for c, p in t.peaks if c in meses][:3]
    previsto = "; ".join(_("{importe} en {mes} (entre {mínimo} y {máximo})", importe=eur(v), mes=nombre_mes(m), mínimo=eur(lo), máximo=eur(hi)) for m, v, lo, hi in total.forecast)
    puntual = sorted((t for t in trends if t.core is not None and t.core < 0.995 and t.level > 0), key=lambda t: t.level * (t.core - 1))[:3]
    return {
        _("Lo que está cambiando"): [cambio(total), *(cambio(t) for t in cambian)],
        _("Lo que viene"): [_("**Gasto total previsto**: {previsto}.", previsto=previsto), *(picos or [_("Ninguna categoría tiene un pico de temporada en esos meses.")])],
        _("Dónde mirar"): [_("**{categoría}**: {importe} al mes en los {n} últimos meses. El {pct} va a comercios a los que vuelves casi todos los meses; "
                             "el resto son compras puntuales.", categoría=nombre_categoria(t.name), importe=eur(t.level), n=12 if t.yearly else 3, pct=por_ciento(t.core * 100))
                           for t in puntual] or [_("Todo tu gasto va a comercios a los que vuelves casi todos los meses.") if trends
                                                 else _("Pon categoría a tus comercios para ver en qué se te va.")],
    }


def en_markdown(secciones: dict[str, list[str]]) -> str:
    """Las frases de la lectura o del informe del mes, como texto con títulos y listas."""
    return con_tildes("\n\n".join(f"## {titulo}\n" + "\n".join(("- " if len(fs) > 1 else "") + f for f in fs)
                                  for titulo, fs in secciones.items()))

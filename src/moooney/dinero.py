"""Una sola manera de redondear y de escribir importes, para que la misma cifra salga igual en toda la app."""

from decimal import ROUND_HALF_UP, Decimal

from moooney.monedas import MONEDAS, actual


def redondea(valor: float, decimales: int = 0) -> float | int:
    """Primero a céntimos (una suma de decimales deja 2088,4999…) y después el medio hacia fuera, como el navegador: con
    `round`, 2.088,50 € salía 2.088 en la página y 2.089 en el gráfico."""
    n = Decimal(str(round(valor, max(decimales, 2)))).quantize(Decimal(1).scaleb(-decimales), ROUND_HALF_UP)
    return float(n) + 0.0 if decimales else int(n)


def eur(valor: float | None, decimales: int = 0, moneda: str | None = None) -> str:
    """1234.5 → «1.235 €», o «1.235 $» si las cuentas van en dólares, con espacio duro para que la cifra no se separe del símbolo al
    partir la línea. `moneda`, solo para un extracto que aún no es de la base."""
    if valor is None:
        return "—"
    m = MONEDAS[moneda] if moneda else actual()
    decimales = min(decimales, m.decimales)
    return f"{redondea(valor, decimales):,.{decimales}f}".translate(str.maketrans(",.", ".,")) + f"\u00a0{m.simbolo}"


def miles(n: int) -> str:
    """1319 → «1.319»: los recuentos llevan el mismo separador que los importes."""
    return f"{n:,}".replace(",", ".")


def cuantos(n: int, uno: str, varios: str | None = None) -> str:
    """«1 movimiento», «6.285 movimientos». `varios`, si el plural no es añadir una «s»."""
    return f"{miles(n)} {uno if n == 1 else varios or uno + 's'}"


MAX_PCT = 1000  # desde aquí un porcentaje no dice nada: de 3 céntimos a 20 € salía «+66.567 %»


def variacion(ahora: float, antes: float | None) -> float | None:
    """Cambio en %, o None si no significa nada: sin gasto antes, o tan poco que se pasa de MAX_PCT. Queda la diferencia en euros."""
    if antes is None or antes <= 0:
        return None
    v = (ahora / antes - 1) * 100
    return v if v < MAX_PCT else None

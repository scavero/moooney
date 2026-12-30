"""Cuánto acierta la previsión del saldo a 30 días, con hogares inventados. La tabla de docs/RELIABILITY.md sale de aquí."""

from collections import defaultdict
from datetime import date, timedelta
from random import Random
from statistics import mean, median

from moooney.analytics import forecast, recurring
from moooney.db import repo
from tests.test_analytics import _tx

DIAS = (10, 20, 30)


def _hogar(r: Random) -> tuple[list[tuple], str]:
    """Diez meses de una casa: nómina, recibos que varían, compras de cada día, caprichos y lo que devuelven los amigos. Nada de
    esto se genera con las cuentas de la previsión: hay meses caros, compras sueltas y nóminas con extra."""
    sueldo, alquiler = r.uniform(1300, 3200), r.uniform(350, 900)
    diario, dia_cobro = sueldo * r.uniform(0.18, 0.4) / 30, r.choice((1, 5, 25, 28))
    extra = {6, 12} if r.random() < 0.4 else set()
    movs, d, fin = [], date(2025, 1, 1), date(2025, 10, 31)
    while d <= fin:
        dia = lambda clave, importe, cat, flujo="expense", d=d: movs.append((d.isoformat(), clave, round(importe, 2), cat, flujo))  # noqa: E731
        if d.day == dia_cobro:
            dia("NOMINA INVENTADA", sueldo * (1.6 if d.month in extra else r.uniform(0.99, 1.01)), "Ingresos", "income")
        if d.day == 3:
            dia("ALQUILER INVENTADO", -alquiler, "Vivienda")
        if d.day == 12:
            dia("LUZ INVENTADA", -r.uniform(35, 75), "Suministros")
        if d.day == 18:
            dia("FIBRA INVENTADA", -39.9, "Suministros")
        if r.random() < 0.45:
            dia(f"TIENDA {r.randrange(8)}", -diario * r.lognormvariate(0.5, 0.7), "Alimentacion")
        if r.random() < 0.02:
            dia(f"COMPRA SUELTA {r.randrange(99)}", -r.uniform(80, 0.35 * sueldo), "Compras")
        if r.random() < 0.05:
            dia("BIZUM RECIBIDO", r.uniform(8, 60), "Transferencias", "income")
        d += timedelta(days=1)
    saldo, con_saldo = r.uniform(500, 6000), []
    for m in movs:
        saldo = round(saldo + m[2], 2)
        con_saldo.append((*m, saldo))
    return con_saldo, date(2025, 9, r.randint(1, 30)).isoformat()


def test_la_prevision_del_saldo_acierta_mas_que_suponer_que_no_cambia(tmp_path):
    """Se le enseña a la app lo ocurrido hasta un día cualquiera y se compara lo que prevé con lo que pasó."""
    r, fallo, sin_prever, sesgo = Random(11), defaultdict(list), defaultdict(list), defaultdict(list)
    for i in range(80):
        movs, hoy = _hogar(r)
        conn = repo.connect(tmp_path / f"{i}.db")
        _tx(conn, [m for m in movs if m[0] <= hoy])
        recurring.store_recurring(conn, recurring.detect_recurring(conn, hoy), "t")
        previsto = forecast.saldo_previsto(conn, hoy)
        conn.close()
        assert len(previsto) == 30
        ahora = [m[-1] for m in movs if m[0] <= hoy][-1]
        gasto_mes = -sum(m[2] for m in movs if m[2] < 0) / 10
        for n in DIAS:
            p = previsto[n - 1]
            real = [m[-1] for m in movs if m[0] <= p["date"]][-1]
            fallo[n].append(abs(p["saldo"] - real) / gasto_mes)
            sesgo[n].append((p["saldo"] - real) / gasto_mes)
            sin_prever[n].append(abs(ahora - real) / gasto_mes)
    for n in DIAS:
        print(f"a {n} días: fallo típico {median(fallo[n]):.1%} del gasto de un mes (9 de cada 10, menos de {sorted(fallo[n])[71]:.1%}); "
              f"suponiendo que no cambia, {median(sin_prever[n]):.1%}; sesgo {mean(sesgo[n]):+.1%}")
        assert median(fallo[n]) < 0.65 * median(sin_prever[n])
        assert abs(mean(sesgo[n])) < 0.1  # ni optimista ni pesimista por sistema
    assert median(fallo[30]) < 0.25

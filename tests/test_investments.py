"""Inversiones frente al IPC. Todo sintético y con la red simulada."""

import re
import time
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from moooney import automation, pais
from moooney.analytics import investments as inv
from moooney.analytics.forecast import project_savings, savings_summary, savings_track
from moooney.categorize.keys import rebuild_clean_keys
from moooney.config import load_settings
from moooney.db import repo
from moooney.demo import build_demo
from moooney.enrich import markets
from moooney.enrich.query import build_fund_query
from moooney.web.app import create_app
from tests.test_phase5 import REPO_CONFIG

HOY = date(2026, 4, 15)


def _fila_ft(dia: str, precio: str) -> str:
    return (f'<tr><td class="x"><span class="mod-ui-hide-small-below">Friday, {dia}</span><span class="y">Fri</span></td>'
            f"<td>1.00</td><td>1.00</td><td>1.00</td><td>{precio}</td><td><span>0</span></td></tr>")


QF = """<script>var fondo = [["12/31/2025",10.0],["01/31/2026",11.0]];
var label_fondo = "PLAN INVENTADO";</script><span class="floatleft">Valor liquidativo: </span><span class="r">11,0 EUR</span>"""


class Red:
    """Internet de mentira: guarda lo pedido."""

    def __init__(self):
        self.pedidos: list[httpx.URL] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.pedidos.append(req.url)
        p = req.url.params
        if "searchsecurities" in req.url.path:
            hay = p["query"] in ("GLOBAL INVENTADO", "ES0123456784")
            return httpx.Response(200, json={"data": {"security": [
                {"name": "Global Inventado A USD", "symbol": "LU0000000001:USD", "xid": "1"},
                {"name": "Global Inventado B", "symbol": "ES0123456784:EUR", "xid": "22"}] if hay else None}})
        if "historical" in req.url.path:
            return httpx.Response(200, json={"html": _fila_ft("April 10, 2026", "1,200.00") + _fila_ft("January 02, 2026", "1,000.00")})
        if "quefondos" in req.url.host:
            return httpx.Response(200, text=QF if p["isin"] == "N1234" else "{NFONDO}")
        return httpx.Response(200, json={"Data": [
            {"Anyo": 2026, "FK_Periodo": m, "Valor": v} for m, v in ((1, 100.0), (2, 101.0), (3, 102.0))]})


@pytest.fixture()
def red(monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    r = Red()
    original = markets.Mercados
    monkeypatch.setattr(markets, "Mercados", lambda conn: original(conn, httpx.MockTransport(r), 0))
    return r


def _base(tmp_path, filas):
    conn = repo.connect(tmp_path / "x.db")
    pais.pon(conn, pais.ESPANA)
    _mete(conn, filas)
    return conn


def _mete(conn, filas):
    with conn:
        for i, (d, k, a, flow) in enumerate(filas):
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at,"
                         " flow_type, category) VALUES (?, ?, ?, ?, ?, 'x', 't', ?, 'Ahorro e inversion')",
                         (f"inv{k}{i}", d, k, k, a, flow))


def test_calculo_a_mano():
    precios = [("2025-12-31", 10.0), ("2026-01-31", 10.0), ("2026-02-28", 12.0), ("2026-03-31", 12.0)]
    ipc = [("2025-12", 100.0), ("2026-01", 100.0), ("2026-02", 110.0)]
    r = inv.calcula([("a", "C", "F", precios, [("2026-01-31", 1000.0), ("2026-02-28", 600.0), ("2026-02-28", -240.0)])],
                    ipc, "2026-03-31")
    f = r.fondos[0]
    assert f.valor == pytest.approx((100 + 50 - 20) * 12) and f.aportado == 1360
    ene, feb, mar = r.meses
    assert (ene.rento, ene.ipc) == (None, 0.0) and mar.rento == 0 and mar.ipc is None
    assert feb.rento == pytest.approx(12 / 10 - 1) and feb.ipc == pytest.approx(0.1)
    assert mar.valor == f.valor and mar.liston == pytest.approx(1000 * 1.1 + 360)  # marzo sin publicar: vale el de febrero
    assert r.acumulado == pytest.approx((1, feb.rento, 0.1))  # solo meses con las dos cifras


def test_aportar_mas_no_es_rentabilidad():
    r = inv.calcula([("a", "C", "F", [("2026-01-01", 10.0)], [("2026-01-01", 100.0), ("2026-02-01", 900.0)])],
                    [("2026-01", 100.0), ("2026-02", 100.0)], "2026-02-28")
    assert r.meses[-1].rento == 0 and r.meses[-1].valor == r.meses[-1].liston == 1000


def test_con_un_solo_fondo_la_rentabilidad_es_la_de_sus_precios():
    precios = [("2026-01-31", 10.0), ("2026-02-03", 11.0), ("2026-02-20", 9.0), ("2026-02-28", 12.0)]
    aportes = [("2026-01-31", 100.0), ("2026-02-03", 5000.0), ("2026-02-20", -900.0), ("2026-02-20", 300.0)]
    r = inv.calcula([("a", "C", "F", precios, aportes)], [("2026-01", 100.0), ("2026-02", 100.0)], "2026-02-28")
    assert r.meses[-1].rento == pytest.approx(0.2) and r.acumulado == pytest.approx((1, 0.2, 0.0))


def test_lo_que_va_de_ano():
    precios = [("2025-11-30", 10.0), ("2025-12-31", 10.0), ("2026-01-31", 11.0), ("2026-02-28", 12.0), ("2026-03-31", 15.0)]
    ipc = [("2025-11", 98.0), ("2025-12", 100.0), ("2026-01", 101.0), ("2026-02", 103.0)]

    def anio(primera, ipc=ipc):
        a = inv.calcula([("a", "C", "F", precios, [(primera, 100.0), ("2026-02-28", 900.0)])], ipc, "2026-03-31").anio
        return a.anio, a.hasta, *(None if v is None else round(v, 6) for v in (a.ipc, a.propio, a.hoy))

    assert anio("2025-11-30") == ("2026", "2026-02", 0.03, 0.2, 0.5)  # hasta febrero, como el IPC; marzo solo en «hoy»
    assert anio("2026-01-31")[2:4] == (0.03, None)  # sin inversiones en enero no se comparan los mismos meses
    hueco = inv.calcula([("a", "C", "F", precios, [("2025-12-31", 100.0), ("2026-01-31", -110.0), ("2026-02-28", 900.0)])], ipc, "2026-03-31").anio
    assert hueco.propio is None  # en febrero no había nada invertido: tampoco son los mismos meses
    assert anio("2025-11-30", ipc[:2]) == ("2026", None, None, None, 0.5)  # enero: el INE aún no ha publicado nada


def test_precio_y_casos_raros():
    s = [("2026-01-31", 10.0), ("2026-02-10", 20.0)]
    assert inv.precio_en(s, "2026-02-05") == pytest.approx(15) and inv.precio_en(s, "2026-01-31") == 10
    assert inv.precio_en(s, "2026-01-10") == 10 and inv.precio_en(s, "2025-01-10") is None
    assert inv.precio_en(s, "2026-06-01") == 20 and inv.precio_en([], "2026-01-01") is None
    r = inv.calcula([("a", "C", "F", s, [("2025-01-01", 50.0), ("2026-01-31", 100.0), ("2026-02-10", -900.0)])],
                    [], "2026-02-10")
    assert r.fondos[0].sin_precio == 1 and r.fondos[0].incompleto and r.fondos[0].valor == 0
    assert r.meses[-1].liston is None and r.acumulado is None
    assert inv.calcula([("a", "C", "F", [], [("2026-01-01", 1.0)])], [], "2026-02-10") is None


def test_lo_que_queda_tras_un_reembolso():
    s = [("2025-03-31", 10.0), ("2026-02-10", 12.3456)]
    ipc = [("2025-02", 98.0), ("2025-03", 100.0), ("2026-01", 101.0), ("2026-02", 102.0), ("2026-03", 103.0)]

    def fondo(aportes, hoy="2026-02-10", precios=s):
        return inv.calcula([("a", "C", "F", precios, aportes)], ipc, hoy).fondos[0]

    # el mismo día, da igual en qué orden vengan: primero se compra
    f = fondo([("2026-02-10", -100.0), ("2026-02-10", 100.0)])
    assert f.valor == 0 and not f.incompleto
    # reembolsarlo todo, con el céntimo que baila al redondear las participaciones, no deja resto ni avisa
    f = fondo([("2025-03-31", 100.0), ("2026-02-10", -123.46)])
    assert f.valor == 0 and not f.incompleto
    assert fondo([("2025-03-31", 100.0), ("2026-02-10", -123.45)]).valor == 0
    # «en un año» necesita precios de todo ese año, como el IPC
    assert fondo([("2025-03-31", 100.0)], "2026-03-31").un_anio is None  # el último precio es de febrero
    assert fondo([("2025-03-31", 100.0)], "2026-03-31", [*s, ("2026-03-31", 13.0)]).un_anio == pytest.approx((0.3, 0.03))


def test_el_coste_medio_de_lo_que_se_traspasa():
    # 100 participaciones a 10 €, se vende la mitad al doble: lo que queda sigue costando 10 € cada una, no 0 €
    assert inv._coste_medio([("d", 1000.0, 100.0), ("d", -1000.0, -50.0)], 0.0, 10.0) == 10
    assert inv._coste_medio([("d", 1000.0, 100.0), ("d", -1000.0, -50.0), ("d", 1000.0, 50.0)], 0.0, 10.0) == 15
    assert inv._coste_medio([("d", 200.0, 10.0)], 10.0, 10.0) == 15  # las que ya había, a su precio
    assert inv._coste_medio([("d", 100.0, 10.0), ("d", -150.0, -10.0), ("d", 90.0, 3.0)], 0.0, 10.0) == 30  # lo vendido del todo ya no pesa


def test_el_segundo_traspaso_de_un_fondo_ya_no_cuenta_con_lo_que_se_llevo_el_primero():
    hoy, uno = "2026-07-01", [("2025-03-01", 1.0), ("2026-07-01", 1.0)]
    a = inv._Extracto("A", "ES1", "A", [("2025-03-01", 10.0), ("2025-08-31", 10.0), ("2025-11-01", 20.0), (hoy, 20.0)],
                      [("2025-03-10", 1000.0), ("2025-11-10", 1000.0)], hoy)  # 100 participaciones a 10 € y otras 50 a 20 €
    b, c = (inv._Extracto(x, f"ES{x}", x, uno, [(d, 10.0)], hoy) for x, d in (("B", "2025-08-10"), ("C", "2026-02-10")))
    a.falta, b.falta, c.falta = -100, 500, 1000  # 50 a B en agosto y 50 a C en febrero
    # tras el primero quedan 50 a 10 € y, con la compra, otras 50 a 20 €: de media, 15 € y no 13,33 €
    assert [round(t.coste, 2) for _, _, t in inv._traspasos([a, b, c], "2025-01-01")] == [500, 750]


def test_solo_sale_el_nombre_del_fondo():
    assert build_fund_query("SUSCRIPCION GLOBAL INVENTADO E SE") == "GLOBAL INVENTADO"
    for k in ("TRANSFERENCIA PARTICULAR ABCD", "TRANSFERENCIA A FAVOR DE MARIA PEREZ GOMEZ", "PLAN DE PENSIONES", "APORTACION"):
        assert build_fund_query(k) is None, k
    assert markets.normaliza_codigo(" es01 2345-6784 ") == "ES0123456784" and markets.normaliza_codigo("n1234") == "N1234"
    assert markets.normaliza_codigo("IE00B4L5Y983") and markets.normaliza_codigo("DE000A0F5UF5")  # ETF conocidos, con letras
    for malo in ("mi fondo", "ES66 0081 5700 23 4567890123", "", "N", "ES0123456789", "ES1023456784"):  # los dos últimos, con una errata
        assert markets.normaliza_codigo(malo) is None


def test_descubre_confirma_y_baja_precios(tmp_path, red):
    conn = _base(tmp_path, [("2026-01-02", "SUSCRIPCION GLOBAL INVENTADO CORTAD", -1000.0, "investment"),
                            ("2026-01-02", "APORTACION", -50.0, "investment")])
    with markets.Mercados(conn) as web:
        assert inv.descubre(conn, lambda _l: None, web) == 1
        assert inv.descubre(conn, lambda _l: None, web) == 0 and len(red.pedidos) == 2  # no repite; quitó una palabra
        c = {c.key: c for c in inv.claves(conn)}
        k = "SUSCRIPCION GLOBAL INVENTADO CORTAD"
        assert [x["code"] for x in c[k].candidatos] == ["ES0123456784"]  # la clase en dólares, fuera
        assert c["APORTACION"].state == "propuesta" and not c["APORTACION"].candidatos
        assert inv.informe(conn, "2026-04-15") is None  # nada cuenta hasta confirmarlo
        assert not inv.confirma(conn, k, "ft:999") and inv.confirma(conn, k, "ft:22")
        assert inv.propone_codigo(conn, "APORTACION", "N1234", web) == 1 and inv.confirma(conn, "APORTACION", "qf:planes/N1234")
        assert inv.propone_codigo(conn, "APORTACION", "N9", web) == 0  # no encontrado: no pisa lo confirmado
        assert inv.refresca(conn, web, hoy=HOY) == []
    r = inv.informe(conn, "2026-04-15")
    assert {f.name for f in r.fondos} == {"Global Inventado B", "PLAN INVENTADO"} and r.ultimo_ipc == "2026-03"
    assert r.fondos[0].valor == pytest.approx(1200)
    salido = " ".join(str(u) for u in red.pedidos)
    assert "1000" not in salido and "2026-01-02" not in salido and "2026%2F01%2F02" not in salido
    assert conn.execute("SELECT COUNT(*) AS n FROM web_calls").fetchone()["n"] == len(red.pedidos)


def test_por_codigo_solo_vale_el_fondo_que_lo_lleva(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    conn = _base(tmp_path, [("2026-01-02", "FONDO A", -100.0, "investment"), ("2026-01-02", "FONDO B", -100.0, "investment")])
    pedidos = []

    def red(req):
        pedidos.append(req.url.host)
        q = req.url.params
        if "quefondos" in req.url.host:
            return httpx.Response(200, text=QF if q["isin"] == "ES0123456784" else "sin ficha")
        if "tearsheet" in req.url.path:
            return httpx.Response(200, text="<th>ISIN</th><td>IE00B4L5Y983</td>" if q["s"] == "ETFA:GER:EUR" else "<td>DE0000000000</td>")
        filas = {"IE00B4L5Y983": [("ETF inventado", "ETFA:GER:EUR", 1), ("ETF inventado", "ETFB:AEX:EUR", 2), ("Otra cosa", "OTRA:GER:EUR", 3)],
                 "LU0000000002": [("Fondo", "LU0000000002:EUR", 4), ("Otra clase", "LU0000000001:EUR", 5)],
                 "FR0000000003": [("Otra clase", "LU0000000001:EUR", 5)]}
        parecidos = [("Se parece", "ESXX:GER:EUR", 8), ("Se parece menos", "ESYY:GER:EUR", 9)]  # lo que da si no conoce el código
        return httpx.Response(200, json={"data": {"security": [
            {"name": n, "symbol": s, "xid": x} for n, s, x in filas.get(q["query"], parecidos)]}})

    with markets.Mercados(conn, httpx.MockTransport(red), 0) as web:
        assert [c.ref for c in web.busca_codigo("ES0123456784")] == ["qf:fondos/ES0123456784"] and pedidos == ["www.quefondos.com"]
        assert web.busca_codigo("ES0999999990") == []  # QueFondos no lo tiene y el FT da otros parecidos
        assert [(c.ref, c.code) for c in web.busca_codigo("IE00B4L5Y983")] == [("ft:1", "IE00B4L5Y983")]  # dos bolsas, el mismo ETF
        assert [c.ref for c in web.busca_codigo("LU0000000002")] == ["ft:4"] and web.busca_codigo("FR0000000003") == []
        # el mismo fondo, encontrado antes en otra fuente: una sola línea en la cartera
        inv._guarda(conn, "FONDO A", "confirmada", markets.Candidato("ft:22", "ES0123456784", "Fondo"))
        assert inv.propone_codigo(conn, "FONDO B", "ES0123456784", web) == 1
        assert inv.confirma(conn, "FONDO B", "qf:fondos/ES0123456784")
        assert {c.key: c.code for c in inv.claves(conn)} == {"FONDO A": "ES0123456784", "FONDO B": "ES0123456784"}
        assert [r[0] for r in conn.execute("SELECT DISTINCT ref FROM investments")] == ["ft:22"]


def test_buscar_sin_resultados_dice_que_hacer(tmp_path, red):
    cfg = build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=8)
    conn = repo.connect(load_settings(cfg).paths.db_path)
    _mete(conn, [("2026-09-02", "TRANSFERENCIA PARTICULAR ABCD", -500.0, "investment")])
    with TestClient(create_app(cfg)) as c:
        def espera(r):
            url = "/pipeline/jobs/" + r.text.split('id="job-', 1)[1].split('"', 1)[0]
            while 'data-job-status="running"' in r.text:
                time.sleep(0.05)
                r = c.get(url)
            assert "job-finished" in r.headers["HX-Trigger"]  # también si acabó antes de responder al lanzarlo
            return r.text
        h = espera(c.post("/investments/discover"))
        assert "pon su código en la lista" in h and 'href="/investments#inv-list"' in h
        assert "Revisar comercios" not in h and "ya están al día" not in h
        assert "Revisar comercios" in espera(c.post("/pipeline/jobs/categorize"))
        assert "Revisar comercios" not in espera(c.post("/pipeline/jobs/alerts"))
    conn.close()


def test_un_fallo_no_impide_el_resto_ni_guarda_basura(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    conn = _base(tmp_path, [("2026-01-02", "SUSCRIPCION GLOBAL INVENTADO", -1000.0, "investment")])
    red = Red()

    def rota(req):
        return httpx.Response(200, text="<html>otra cosa") if "ft.com" in req.url.host else red(req)

    with markets.Mercados(conn, httpx.MockTransport(rota), 0) as web:
        assert inv.descubre(conn, lambda _l: None, web) == 0
        assert inv.claves(conn)[0].state is None  # se reintentará
        inv._guarda(conn, "SUSCRIPCION GLOBAL INVENTADO", "confirmada", markets.Candidato("ft:22", "ES0123456784", "G"))
        assert inv.refresca(conn, web, hoy=HOY) == ["los precios de G"]
    assert conn.execute("SELECT COUNT(*) AS n FROM cpi").fetchone()["n"] == 3
    assert conn.execute("SELECT COUNT(*) AS n FROM investment_prices").fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM web_calls WHERE status = 'error'").fetchone()["n"] == 2


def test_la_vigilancia_solo_sale_si_hay_algo_confirmado(tmp_path, red):
    cfg = build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=8)
    s = load_settings(cfg)
    conn = repo.connect(s.paths.db_path)
    with conn:
        conn.execute("DELETE FROM investments")
    assert "precios e IPC" not in automation.daily(s, cfg.parent, lambda _l: None, today=HOY) and not red.pedidos
    inv._guarda(conn, conn.execute("SELECT concept_clean AS k FROM transactions WHERE flow_type = 'investment'").fetchone()["k"],
                "confirmada", markets.Candidato("ft:22", "ES0123456784", "G"))
    assert "precios e IPC" in automation.daily(s, cfg.parent, lambda _l: None, today=HOY) and red.pedidos


def test_pagina_de_la_demo_y_recorrido(tmp_path, red):
    cfg = build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=8)
    with TestClient(create_app(cfg)) as c:
        h = c.get("/investments").text
        assert "IPC acumulado en 2026" in h and "Tu revalorización en 2026" in h
        assert "inventado" in h and "a la inflación" in h and "Mes a mes" in h and 'id="chart-inv"' in h
        t = c.get("/trends").text
        assert 'href="/investments"' in t and 'id="ahorro"' not in t
        assert 'id="ahorro"' in h and "inversiones sin precio" not in h
        conn = repo.connect(load_settings(cfg).paths.db_path)
        _mete(conn, [("2026-09-02", "TRANSFERENCIA PARTICULAR ABCD", -500.0, "investment")])
        h = c.get("/investments").text
        assert "inversiones sin precio" in h and "Tú contra el IPC" in h and "Tu cartera" in h  # lo nuevo cuenta por lo aportado
        assert "sin buscar" in h and "nada (el concepto no dice" in h and "Para buscarla se" in h
        clave = {"key": "TRANSFERENCIA PARTICULAR ABCD"}
        assert "no parece un código" in c.post("/investments/code", data={**clave, "code": "hola"}).text
        assert "No aparece" in c.post("/investments/code", data={**clave, "code": "LU9999999998"}).text
        assert c.post("/investments/code", data={"key": "OTRA", "code": "N1234"}).status_code == 404
        h = c.post("/investments/code", data={**clave, "code": "ES0123456784"}).text
        assert "por confirmar" in h and "Global Inventado B" in h
        assert c.post("/investments/confirm", data={**clave, "ref": "ft:1"}).status_code == 404
        assert "Inversión confirmada" in c.post("/investments/confirm", data={**clave, "ref": "ft:22"}).text
        c.post("/investments/forget", data=clave)
        assert "no se sigue" in c.post("/investments/ignore", data=clave).text
        assert "no cuenta como rentabilidad" in c.post("/investments/kind", data={**clave, "ahorro": "1"}).text
        fila = conn.execute("SELECT subcategory, flow_type FROM transactions WHERE concept_clean = ?", (clave["key"],)).fetchone()
        assert tuple(fila) == (inv.AHORRO, "investment") and "inversiones sin precio" not in c.get("/investments").text
        assert "Vuelve a contar" in c.post("/investments/kind", data={**clave, "ahorro": "0"}).text
        assert "inversiones sin precio" in c.get("/investments").text
        assert c.post("/investments/kind", data={"key": "OTRA", "ahorro": "1"}).status_code == 404
        assert "según lo que apuntaste" in c.post("/investments/today", data={"aparte": "310.4", "sin_precio": "45"}).text
        h = c.post("/investments/today", data={"aparte": "90000"}).text
        assert "apuntaste 90.000" in h and "solo se ven entrar" in h and "porque has sacado más" not in h
        c.post("/investments/today", data={"aparte": "310.4", "sin_precio": "45"})
        assert "cero o más" in c.post("/investments/today", data={"aparte": "-3"}).text
        assert "cero o más" in c.post("/investments/today", data={"aparte": "nan"}).text and inv.apunte(conn, "aparte")[1] == 310.4
        assert "1.234" in c.post("/investments/today", data={"ref": "demo:1", "vale": "1234"}).text
        assert c.post("/investments/today", data={"ref": "otro", "vale": "1"}).status_code == 400
        assert "cero o más" in c.post("/investments/today", data={"ref": "demo:1", "vale": "x"}).text
        c.post("/investments/today", data={"aparte": "", "sin_precio": "", "ref": "demo:1", "vale": ""})
        assert inv.apunte(conn, "fondo:demo:1") is None
        assert inv.apunte(conn, "aparte") is inv.apunte(conn, "sin_precio") is None
        assert c.post("/investments/discover").status_code == 200
        conn.close()


def test_las_cifras_de_la_pagina_cuadran_a_la_vista(tmp_path, red):
    """Cada diferencia es la resta de lo que se enseña, y lo aportado no sale nunca en negativo."""
    cfg = build_demo(tmp_path / "d", source_config=REPO_CONFIG)
    with TestClient(create_app(cfg)) as c:
        h = c.get("/investments").text.replace("−", "-")

        def cifras(trozo):
            return [float(x.replace(".", "").replace(",", ".")) for x in re.findall(r"([+-]?[\d.]+(?:,\d+)?)\u00a0[%€]", trozo)]
        filas = [cifras(f) for f in h.split("Mes a mes, en una tabla")[1].split("</table>")[0].split("<tr>")[2:]]
        filas = [f[-3:] for f in filas if len(f) == 5]  # valor (dos veces), inversiones, IPC y diferencia
        assert len(filas) > 6 and all(round(a - b, 1) == d for a, b, d in filas), filas
        vale = cifras(h.split('class="inv-hero">')[1].split("</div>")[0])[0]
        gana, puesto = cifras(h.split('class="inv-hero">')[1].split("</strong> sobre")[0])[1], cifras(h.split("</strong> sobre")[1])[0]
        assert vale - puesto == gana
        h = c.post("/investments/today", data={"ref": "demo:1", "vale": "0"}).text
        resumen = h.split('id="inv-resumen"')[1].split("<details")[0]
        assert "ganados</strong>." in resumen and "Has puesto −" not in h and ">−" not in h.split("Tu cartera")[1].split("</table>")[0]


def test_el_ahorro_aparte_no_se_revaloriza_y_las_cifras_cuadran(tmp_path):
    conn = _base(tmp_path, [("2026-01-31", "FONDO A", -1000.0, "investment"), ("2026-02-10", "FONDO SIN IDENTIFICAR", -300.0, "investment"),
                            ("2026-02-28", "A MI HUCHA", -200.0, "investment"), ("2026-03-05", "A MI HUCHA", 50.0, "investment")])
    inv._guarda(conn, "FONDO A", "confirmada", markets.Candidato("r", "C", "A"))
    with conn:
        conn.execute("UPDATE transactions SET subcategory = ? WHERE concept_clean = 'A MI HUCHA'", (inv.AHORRO,))
        conn.executemany("INSERT INTO investment_prices (ref, date, price) VALUES ('r', ?, ?)",
                         [("2026-01-31", 10.0), ("2026-02-28", 11.0), ("2026-03-31", 12.0)])
        conn.executemany("INSERT INTO cpi (month, value) VALUES (?, ?)", [("2026-01", 100.0), ("2026-02", 101.0)])
    t = savings_track(conn, "2026-03-31", first="2026-01-01")
    assert t["valor"] == [1000, 1100 + 300, 1200 + 300] and t["aportado"] == t["invertido"] == [1000, 1300, 1300]
    assert t["aparte"] == [0, 200, 150] and t["sin_valorar"] == 300
    assert t["liston"] == [1000, 1010 + 300, 1010 + 300]
    s = savings_summary(conn, "2026-03-31", first="2026-01-01", years=1, rate=0.1)
    assert (s["inversiones_valen_hoy"], s["ahorro_aparte"], s["aportado_a_inversion"]) == (1500, 150, 1300)
    assert s["inversiones_van"] == "ganando" and s["inversiones_ganancia_o_perdida"] == 200  # lo mismo que dice la página: 1500 de valor menos 1300 puestos
    assert s["ahorrado_total"] == s["ahorrado_menos_apartado"] + s["ahorro_aparte"] + s["aportado_a_inversion"]
    # confirmar después como fondo no la cuela en la rentabilidad
    inv._guarda(conn, "A MI HUCHA", "confirmada", markets.Candidato("r", "C", "A"))
    assert savings_track(conn, "2026-03-31", first="2026-01-01")["valor"][-1] == 1500


def test_proyeccion_con_ahorro_aparte_reparte_lo_que_hay():
    s = project_savings(0, neto=300, aporte=400, n=12, inv0=1000, aparte=200)  # faltan 300: se recorta a la mitad
    assert s["mes_suelo"] == 1 and s["cuenta"] == 0
    assert s["aportado"] == pytest.approx(200 * 12) and s["apartado"] == pytest.approx(100 * 12) and s["pot"] == pytest.approx(3400)
    s = project_savings(0, neto=600, aporte=400, n=12, inv0=1000, rate=0.05, aparte=200)
    assert s["mes_suelo"] is None and s["apartado"] == 2400 and s["pot"] > 1000 + 4800  # los intereses, solo a la inversión


def test_sacar_de_la_hucha_mas_de_lo_que_se_vio_entrar(tmp_path):
    conn = _base(tmp_path, [("2026-01-10", "HUCHA", -100.0, "investment"), ("2026-02-10", "HUCHA", 400.0, "investment"),
                            ("2026-03-10", "HUCHA", -50.0, "investment"), ("2026-01-15", "NOMINA", 1000.0, "income")])
    with conn:
        conn.execute("UPDATE transactions SET subcategory = ? WHERE concept_clean = 'HUCHA'", (inv.AHORRO,))
    t = savings_track(conn, "2026-03-31", first="2026-01-01")
    assert t["aparte_visto"] is None
    assert t["aparte_previo"] == 300 and t["aparte"] == [400, 0, 50]  # ya tenía al menos 300 €: nunca queda en negativo
    s = savings_summary(conn, "2026-03-31", first="2026-01-01")
    assert s["ahorro_aparte"] == 50 and s["ahorrado_total"] == 1000 and s["ahorro_aparte_que_ya_habia_antes_como_minimo"] == 300


def test_lo_que_el_usuario_apunta_manda_sobre_lo_deducido(tmp_path, monkeypatch):
    class Hoy(date):
        @classmethod
        def today(cls):
            return cls(2026, 2, 28)
    monkeypatch.setattr(inv, "date", Hoy)
    conn = _base(tmp_path, [("2026-01-10", "HUCHA", -100.0, "investment"), ("2026-02-10", "HUCHA", 400.0, "investment"),
                            ("2026-03-10", "HUCHA", -50.0, "investment"), ("2026-01-15", "BTC", -30.0, "investment"),
                            ("2026-03-15", "BTC", -10.0, "investment")])
    with conn:
        conn.execute("UPDATE transactions SET subcategory = ? WHERE concept_clean = 'HUCHA'", (inv.AHORRO,))
    inv.apunta(conn, "aparte", 120)  # más de lo deducido: ya había más antes
    t = savings_track(conn, "2026-03-31", first="2026-01-01")
    assert t["aparte_visto"] == -300  # se había sacado más de lo que se vio entrar
    assert t["aparte_previo"] == 420 and t["aparte"] == [520, 120, 170] and t["aparte_sin_rastro"] == 0
    with conn:  # se saca otra vez antes del apunte: lo deducido ya no cabe en lo apuntado
        conn.execute("UPDATE transactions SET amount = 0 WHERE amount = 400")
    inv.apunta(conn, "aparte", 60)  # se vieron entrar 100: 40 salieron de allí mismo
    inv.apunta(conn, "sin_precio", 78)
    t = savings_track(conn, "2026-03-31", first="2026-01-01")
    assert t["aparte_previo"] == 0 and t["aparte"] == [100, 60, 110] and t["aparte_sin_rastro"] == 40
    assert t["valor"] == t["aportado"] == [30, 78, 88] and t["sin_valorar"] == 88
    s = savings_summary(conn, "2026-03-31", first="2026-01-01")
    assert s["ahorro_aparte"] == 110 and s["ahorro_aparte_apuntado_por_el_usuario_el"] == "2026-02-28"
    assert t["apartado"] == 150 and s["ahorrado_total"] == 0  # sin ingresos ni gastos: los 40 que salieron de la hucha no son ahorro ni gasto
    inv.apunta(conn, "aparte", None)
    assert savings_track(conn, "2026-03-31", first="2026-01-01")["aparte"] == [100, 100, 150]


def test_lo_que_dice_el_banco_corrige_las_participaciones(tmp_path, monkeypatch):
    class Hoy(date):
        @classmethod
        def today(cls):
            return cls(2026, 2, 28)
    monkeypatch.setattr(inv, "date", Hoy)
    conn = _base(tmp_path, [("2026-01-31", "FONDO A", -1000.0, "investment"), ("2026-03-31", "FONDO A", -120.0, "investment")])
    inv._guarda(conn, "FONDO A", "confirmada", markets.Candidato("r", "C", "A"))
    with conn:
        conn.executemany("INSERT INTO investment_prices (ref, date, price) VALUES ('r', ?, ?)",
                         [("2026-01-31", 10.0), ("2026-02-28", 11.0), ("2026-03-31", 12.0)])

    def fondo(dia):
        f = inv.informe(conn, dia).fondos[0]
        return round(f.valor, 2), round(f.aportado, 2), round(f.ajuste, 2)

    assert fondo("2026-02-28") == (1100, 1000, 0)
    inv.apunta_valor(conn, "r", 1650)  # 150 participaciones y se vieron comprar 100: las otras 50 ya estaban
    assert fondo("2026-02-28") == (1650, 1500, 500)
    assert fondo("2026-03-31") == (160 * 12, 1620, 500)  # después sigue al precio y a lo que se aporta
    assert savings_track(conn, "2026-03-31", first="2026-01-01")["inversion_previa"] == 500
    inv.apunta_valor(conn, "r", 990)  # 90: faltan 10, que salieron sin verse
    assert fondo("2026-02-28") == (990, 890, -110) and fondo("2026-03-31") == (1200, 1010, -110)
    _mete(conn, [("2025-01-01", "X", 0.0, "expense")] * 2 + [("2025-12-31", "FONDO A", -1.0, "investment")])  # un extracto más antiguo no lo descuadra
    assert fondo("2026-02-28")[0] == 990
    inv.apunta_valor(conn, "r", None)
    assert fondo("2026-03-31")[2] == 0


def test_un_traspaso_entre_fondos_no_es_dinero_que_entra_ni_sale(tmp_path, monkeypatch):
    class Hoy(date):
        @classmethod
        def today(cls):
            return cls(2026, 4, 30)
    monkeypatch.setattr(inv, "date", Hoy)
    conn = _base(tmp_path, [("2026-01-31", "FONDO A", -1000.0, "investment"), ("2026-02-28", "FONDO B", -500.0, "investment"),
                            ("2026-01-31", "PLAN C", -100.0, "investment"), ("2026-04-30", "FONDO B", -500.0, "investment")])
    for k, code in (("FONDO A", "ES0000000001"), ("FONDO B", "ES0000000002"), ("PLAN C", "N1")):
        inv._guarda(conn, k, "confirmada", markets.Candidato(k, code, k))
    with conn:
        conn.executemany("INSERT INTO investment_prices (ref, date, price) VALUES (?, ?, ?)", [
            (k, d, p) for k, ps in (("FONDO A", (10, 12, 15, 15)), ("FONDO B", (5, 5, 5, 5)), ("PLAN C", (1, 1, 1, 1)))
            for d, p in zip(("2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"), ps, strict=True)])

    def mira(**valores):
        for k, v in valores.items():
            inv.apunta_valor(conn, k.replace("_", " "), v)
        r = inv.informe(conn, "2026-04-30")
        return r, {f.ref: (round(f.valor, 2), round(f.aportado, 2), round(f.ajuste, 2)) for f in r.fondos}

    antes, _ = mira()
    # 80 de las 100 de A (960 € el 28 de febrero, que costaron 800) son 192 de B; las otras 20 de B ya estaban
    r, f = mira(FONDO_A=300, FONDO_B=(200 + 192 + 20) * 5)
    assert f["FONDO A"] == (300, 200, 0) and f["FONDO B"] == (2060, 1000 + 800 + 100, 100) and f["PLAN C"] == (100, 100, 0)
    t = r.fondos[0].traspasos[0]
    assert (t.dia, t.de, t.a, round(t.euros, 2), round(t.coste, 2)) == ("2026-02-28", "FONDO A", "FONDO B", 960, 800)
    assert [round(m.aportado) for m in r.meses] == [round(m.aportado) + x for m, x in zip(antes.meses, (0, 100, 100, 100), strict=True)]
    assert [round(m.valor) for m in r.meses] == [1100, 1300 + 500 + 100, 100 + 300 + 1560, 2460]
    assert r.meses[1].rento == pytest.approx(1300 / 1100 - 1)  # febrero, con A aún entera

    r, f = mira(FONDO_A=300, FONDO_B=1000, PLAN_C=1060)  # a un plan de pensiones no se puede traspasar: es dinero que salió
    assert not any(x.traspasos for x in r.fondos) and f["FONDO A"][2] == -1200 and f["PLAN C"] == (1060, 1060, 960)
    r, f = mira(FONDO_A=1470, FONDO_B=1030, PLAN_C=None)  # un 2 % es redondeo, no un traspaso
    assert not any(x.traspasos for x in r.fondos) and f["FONDO A"][0] == 1470 and f["FONDO B"][0] == 1030


def test_lo_que_sobra_tras_un_traspaso_ya_estaba_en_el_fondo_de_origen(tmp_path, monkeypatch):
    class Hoy(date):
        @classmethod
        def today(cls):
            return cls(2026, 5, 31)
    monkeypatch.setattr(inv, "date", Hoy)
    conn = _base(tmp_path, [("2026-01-31", "FONDO A", -1000.0, "investment"), ("2026-04-30", "FONDO B", -500.0, "investment")])
    for k, code in (("FONDO A", "ES0000000001"), ("FONDO B", "ES0000000002")):
        inv._guarda(conn, k, "confirmada", markets.Candidato(k, code, k))
    with conn:
        conn.executemany("INSERT INTO investment_prices (ref, date, price) VALUES (?, ?, ?)", [
            ("FONDO A", "2026-01-31", 10), ("FONDO A", "2026-04-30", 15), ("FONDO A", "2026-05-31", 15),
            ("FONDO B", "2026-01-31", 5), ("FONDO B", "2026-04-30", 5), ("FONDO B", "2026-05-31", 5)])
    inv.apunta_valor(conn, "FONDO A", 75)  # quedan 5
    inv.apunta_valor(conn, "FONDO B", 500 + 1800)  # 1.800 € son 120 de A: 95 de las 100 que se vieron comprar y 25 de antes

    def mira():
        r = inv.informe(conn, "2026-05-31")
        return r, {f.ref: (round(f.valor, 2), round(f.aportado, 2), round(f.ajuste, 2)) for f in r.fondos}

    r, f = mira()
    assert f == {"FONDO A": (75, 50, 250), "FONDO B": (2300, 500 + 1200, 0)}
    assert round(r.fondos[0].traspasos[0].euros, 2) == 1800 and round(r.meses[0].valor) == round(r.meses[0].aportado) == 1250
    _mete(conn, [("2025-01-01", "SUPER", -5.0, "expense")])
    with conn:  # la tarjeta empieza antes: no dice nada de cuándo empezó el fondo
        conn.execute("UPDATE transactions SET account = 'tarjeta', category = NULL WHERE concept = 'SUPER'")
    assert mira()[1] == f
    with conn:  # si la cuenta ya se veía antes, A empezó de cero: lo que sobra en B no era suyo
        conn.execute("UPDATE transactions SET account = 'x' WHERE concept = 'SUPER'")
    f = mira()[1]
    assert f["FONDO A"] == (75, 50, 0) and f["FONDO B"] == (2300, 500 + 950 + 375, 375)


def test_un_traspaso_no_deja_el_fondo_de_origen_en_negativo():
    def extracto(ref, aportes, falta):
        return inv._Extracto(ref, "ES0000000001", ref, [("2026-01-01", 1.0), ("2026-06-30", 1.0)], aportes, "2026-06-30", falta)
    a = extracto("A", [("2026-01-01", 100.0), ("2026-02-01", -90.0), ("2026-03-01", 100.0)], -80.0)
    b, c = extracto("B", [("2026-01-01", 10.0)], 50.0), extracto("C", [("2026-05-01", 10.0)], 30.0)
    ts = [t for *_, t in inv._traspasos([a, b, c], "2025-12-31")]
    assert [(t.a, t.dia, round(t.euros, 6), round(t.coste, 6)) for t in ts] == [("B", "2026-03-01", 50, 50), ("C", "2026-05-01", 30, 30)]
    assert a.falta == b.falta == c.falta == 0


def test_la_proyeccion_no_saca_de_la_hucha_mas_de_lo_que_tiene():
    s = project_savings(1000, neto=-100, aporte=0, n=12, inv0=0, aparte=-100, aparte0=250)
    assert s["apartado"] == -250 and s["cuenta"] == pytest.approx(1000 - 1200 + 250) and s["mes_suelo"] is None


def test_vender_por_mas_de_lo_puesto_no_resta_de_lo_demas(tmp_path):
    conn = _base(tmp_path, [("2026-01-10", "FONDO SIN IDENTIFICAR", -300.0, "investment"),
                            ("2026-02-01", "TRANSFERENCIA A PARTICULAR ABCD BTC", -102.0, "investment"),
                            ("2026-02-27", "TRANSFERENCIA DE PARTICULAR WXYZ BTC", 442.0, "investment"),
                            ("2026-03-05", "TRANSFERENCIA A PARTICULAR ABCD BTC", -20.0, "investment")])
    t = savings_track(conn, "2026-03-31", first="2026-01-01")
    assert t["valor"] == [300, 300, 320] and t["sin_valorar"] == 320
    assert t["invertido"] == [300, -40, -20]  # el dinero que entró y salió, tal cual


def test_en_bolsa_vender_todos_los_titulos_no_deja_nada_aunque_se_pierda(tmp_path):
    conn = _base(tmp_path, [("2026-01-10", "COMPRA 2,00 ETF.FONDO DEL AIRE EN MERCADOS EXTRANJEROS CONTRATO 1", -200.0, "investment"),
                            ("2026-02-10", "VENTA 1,00 ETF.FONDO DEL AIRE EN MERCADOS EXTRANJEROS CONTRATO 1", 40.0, "investment"),
                            ("2026-03-10", "VENTA 1,00 ETF.FONDO DEL AIRE EN MERCADOS EXTRANJEROS CONTRATO 1", 40.0, "investment")])
    rebuild_clean_keys(conn)
    assert savings_track(conn, "2026-03-31", first="2026-01-01")["valor"] == [200, 160, 0]

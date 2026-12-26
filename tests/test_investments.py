"""Inversiones frente al IPC. Todo sintético y con la red simulada."""

from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from moooney import automation
from moooney.analytics import investments as inv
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
            hay = p["query"] in ("GLOBAL INVENTADO", "ES0123456789")
            return httpx.Response(200, json={"data": {"security": [
                {"name": "Global Inventado A USD", "symbol": "LU0000000001:USD", "xid": "1"},
                {"name": "Global Inventado B", "symbol": "ES0123456789:EUR", "xid": "22"}] if hay else None}})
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
    assert f.liston == pytest.approx(1000 * 1.1 + 360)  # marzo sin publicar: vale el de febrero
    ene, feb, mar = r.meses
    assert (ene.rento, ene.ipc) == (None, 0.0) and mar.rento == 0 and mar.ipc is None
    assert feb.rento == pytest.approx(12 / 10 - 1) and feb.ipc == pytest.approx(0.1)
    assert mar.valor == f.valor and mar.liston == pytest.approx(f.liston)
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


def test_precio_y_casos_raros():
    s = [("2026-01-31", 10.0), ("2026-02-10", 20.0)]
    assert inv.precio_en(s, "2026-02-05") == pytest.approx(15) and inv.precio_en(s, "2026-01-31") == 10
    assert inv.precio_en(s, "2026-01-10") == 10 and inv.precio_en(s, "2025-01-10") is None
    assert inv.precio_en(s, "2026-06-01") == 20 and inv.precio_en([], "2026-01-01") is None
    r = inv.calcula([("a", "C", "F", s, [("2025-01-01", 50.0), ("2026-01-31", 100.0), ("2026-02-10", -900.0)])],
                    [], "2026-02-10")
    assert r.fondos[0].sin_precio == 1 and r.fondos[0].incompleto and r.fondos[0].valor == 0
    assert r.fondos[0].liston is None and r.acumulado is None
    assert inv.calcula([("a", "C", "F", [], [("2026-01-01", 1.0)])], [], "2026-02-10") is None


def test_solo_sale_el_nombre_del_fondo():
    assert build_fund_query("SUSCRIPCION GLOBAL INVENTADO E SE") == "GLOBAL INVENTADO"
    for k in ("TRANSFERENCIA PARTICULAR ABCD", "TRANSFERENCIA A FAVOR DE MARIA PEREZ GOMEZ", "PLAN DE PENSIONES", "APORTACION"):
        assert build_fund_query(k) is None, k
    assert markets.normaliza_codigo(" es01 2345-6789 ") == "ES0123456789" and markets.normaliza_codigo("n1234") == "N1234"
    for malo in ("mi fondo", "ES66 0081 5700 23 4567890123", "", "N"):
        assert markets.normaliza_codigo(malo) is None


def test_descubre_confirma_y_baja_precios(tmp_path, red):
    conn = _base(tmp_path, [("2026-01-02", "SUSCRIPCION GLOBAL INVENTADO CORTAD", -1000.0, "investment"),
                            ("2026-01-02", "APORTACION", -50.0, "investment")])
    with markets.Mercados(conn) as web:
        assert inv.descubre(conn, lambda _l: None, web) == 1
        assert inv.descubre(conn, lambda _l: None, web) == 0 and len(red.pedidos) == 2  # no repite; quitó una palabra
        c = {c.key: c for c in inv.claves(conn)}
        k = "SUSCRIPCION GLOBAL INVENTADO CORTAD"
        assert [x["code"] for x in c[k].candidatos] == ["ES0123456789"]  # la clase en dólares, fuera
        assert c["APORTACION"].state == "propuesta" and not c["APORTACION"].candidatos
        assert inv.informe(conn, "2026-04-15") is None  # nada cuenta hasta confirmarlo
        assert not inv.confirma(conn, k, "ft:999") and inv.confirma(conn, k, "ft:22")
        assert inv.propone_codigo(conn, "APORTACION", "N1234", web) == 1 and inv.confirma(conn, "APORTACION", "qf:planes/N1234")
        assert inv.propone_codigo(conn, "APORTACION", "N9", web) == 0  # no encontrado: no pisa lo confirmado
        assert inv.refresca(conn, web, hoy=HOY) == []
    r = inv.informe(conn, "2026-04-15")
    assert {f.name for f in r.fondos} == {"Global Inventado B", "PLAN INVENTADO"} and r.ultimo_ipc == "2026-03"
    assert r.fondos[0].valor == pytest.approx(1200) and r.fondos[0].liston == pytest.approx(1020)
    salido = " ".join(str(u) for u in red.pedidos)
    assert "1000" not in salido and "2026-01-02" not in salido and "2026%2F01%2F02" not in salido
    assert conn.execute("SELECT COUNT(*) AS n FROM web_calls").fetchone()["n"] == len(red.pedidos)


def test_un_fallo_no_impide_el_resto_ni_guarda_basura(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    conn = _base(tmp_path, [("2026-01-02", "SUSCRIPCION GLOBAL INVENTADO", -1000.0, "investment")])
    red = Red()

    def rota(req):
        return httpx.Response(200, text="<html>otra cosa") if "ft.com" in req.url.host else red(req)

    with markets.Mercados(conn, httpx.MockTransport(rota), 0) as web:
        assert inv.descubre(conn, lambda _l: None, web) == 0
        assert inv.claves(conn)[0].state is None  # se reintentará
        inv._guarda(conn, "SUSCRIPCION GLOBAL INVENTADO", "confirmada", markets.Candidato("ft:22", "ES0123456789", "G"))
        assert any("ft" in f for f in inv.refresca(conn, web, hoy=HOY))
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
                "confirmada", markets.Candidato("ft:22", "ES0123456789", "G"))
    assert "precios e IPC" in automation.daily(s, cfg.parent, lambda _l: None, today=HOY) and red.pedidos


def test_pagina_de_la_demo_y_recorrido(tmp_path, red):
    cfg = build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=8)
    with TestClient(create_app(cfg)) as c:
        h = c.get("/investments").text
        assert "inventado" in h and "a la inflación" in h and "Mes a mes" in h and 'id="chart-inv"' in h
        assert 'href="/investments"' in c.get("/trends").text
        conn = repo.connect(load_settings(cfg).paths.db_path)
        _mete(conn, [("2026-09-02", "TRANSFERENCIA PARTICULAR ABCD", -500.0, "investment")])
        h = c.get("/investments").text
        assert "sin buscar" in h and "nada (los conceptos no dicen" in h
        clave = {"key": "TRANSFERENCIA PARTICULAR ABCD"}
        assert "no parece un código" in c.post("/investments/code", data={**clave, "code": "hola"}).text
        assert "No aparece" in c.post("/investments/code", data={**clave, "code": "LU9999999999"}).text
        assert c.post("/investments/code", data={"key": "OTRA", "code": "N1234"}).status_code == 404
        h = c.post("/investments/code", data={**clave, "code": "ES0123456789"}).text
        assert "por confirmar" in h and "Global Inventado B" in h
        assert c.post("/investments/confirm", data={**clave, "ref": "ft:1"}).status_code == 404
        assert "Inversión confirmada" in c.post("/investments/confirm", data={**clave, "ref": "ft:22"}).text
        c.post("/investments/forget", data=clave)
        assert "no se sigue" in c.post("/investments/ignore", data=clave).text
        assert c.post("/investments/discover").status_code == 200
        conn.close()

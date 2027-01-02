"""Extractos de cualquier banco: leer, comprobar, aprender, no duplicar y deshacer. Todos los datos son inventados."""

import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

from moooney.categorize.normalize import clean_concept
from moooney.db import repo
from moooney.ingest import perfil as perfiles
from moooney.ingest.formatos import lee_formato
from moooney.ingest.leer import leer_extracto
from moooney.ingest.load import ingest_directory, undo_import
from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import HeaderError, ParseError
from moooney.ingest.tablas import lee_tabla
from moooney.ingest.valores import decimal_de, lee_fecha, lee_importe, orden_de_fechas
from moooney.web.app import create_app
from tests.conftest import make_santander_xlsx

ALEMAN = '''Kontonummer:;DE00 0000 0000 0000 0000 00
Kontostand vom 28.02.2026:;1.334,50 EUR

Buchungstag;Wertstellung;Buchungstext;Auftraggeber/Empfänger;Verwendungszweck;Betrag (EUR);Saldo (EUR)
27.02.26;27.02.26;Kartenzahlung;SUPERMARKT ERFUNDEN BERLIN;Einkauf 0815;-65,50;1.334,50
25.02.26;25.02.26;Überweisung;Klara Beispiel;Miete März;-900,00;1.400,00
24.02.26;24.02.26;Gehalt;MUSTERFIRMA GMBH;Lohn 02/26;2.300,00;2.300,00
'''.encode("cp1252")

IRLANDES = b'''Transaction Date,Description,Debit,Credit,Balance
03/02/2026,POS INVENTED GROCER DUBLIN,12.50,,"1,087.50"
02/02/2026,SALARY MADE UP LTD,,"1,050.00","1,100.00"
01/02/2026,DIRECT DEBIT FAKE ENERGY,45.00,,50.00
'''

FRANCES = "Date;Libellé;Débit;Crédit\n31/01/2026;CARTE 30/01 BOULANGERIE IMAGINAIRE;-4,20;\n30/01/2026;VIR SEPA RECU SOCIETE FICTIVE;;1 850,00\n29/01/2026;PRLV SEPA ELECTRICITE INVENTEE;-60,10;\n".encode()

NEOBANCO = b'''Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance
CARD_PAYMENT,Current,2026-03-01 10:00:00,2026-03-02 09:00:00,Cafe Inventado,-3.20,0.00,EUR,COMPLETED,96.80
ATM,Current,2026-03-03 10:00:00,2026-03-03 11:00:00,Cash withdrawal at Nowhere,-50.00,1.00,EUR,COMPLETED,45.80
CARD_PAYMENT,Current,2026-03-04 10:00:00,,Tienda Rechazada,-20.00,0.00,EUR,DECLINED,
TRANSFER,Current,2026-03-05 10:00:00,2026-03-05 10:00:01,Transfer from Klara Beispiel,30.00,0.00,EUR,COMPLETED,75.80
'''

OFX = b'''OFXHEADER:100
DATA:OFXSGML
CHARSET:1252

<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR
<BANKACCTFROM><BANKID>0000<ACCTID>00001234567<ACCTTYPE>CHECKING</BANKACCTFROM>
<BANKTRANLIST>
<STMTTRN><TRNTYPE>POS<DTPOSTED>20260302120000<TRNAMT>-3.20<FITID>1<NAME>CAFE &amp; INVENTADO</STMTTRN>
<STMTTRN><TRNTYPE>DIRECTDEBIT<DTPOSTED>20260301<TRNAMT>-40.00<FITID>2<NAME>LUZ FICTICIA</STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>'''

CAMT = '''<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>
<Acct><Id><IBAN>DE00000000000000000000</IBAN></Id></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">100.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">{final}</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
<Ntry><Amt Ccy="{moneda}">30.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-03-01</Dt></BookgDt>
<NtryDtls><TxDtls><RltdPties><Cdtr><Nm>Klara Beispiel</Nm></Cdtr></RltdPties><RmtInf><Ustrd>cena</Ustrd></RmtInf></TxDtls></NtryDtls>
<AddtlNtryInf>SEPA Überweisung</AddtlNtryInf></Ntry>
<Ntry><Amt Ccy="EUR">5.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>PDNG</Sts><BookgDt><Dt>2026-03-02</Dt></BookgDt></Ntry>
</Stmt></BkToCstmrStmt></Document>'''


def _lee(content: bytes, cuenta: str = "prueba"):
    filas = lee_tabla(content)[1]
    p, dudas = perfiles.propone(filas)
    r = perfiles.aplica(filas, p, cuenta)
    return p, dudas, r, perfiles.comprueba(r.movs)


# ---------- fechas e importes ----------

@pytest.mark.parametrize("texto,orden,iso", [
    ("31/12/2025", "dmy", "2025-12-31"), ("12/31/2025", "mdy", "2025-12-31"), ("2025-12-31T10:00:00", "dmy", "2025-12-31"),
    ("20251231", "dmy", "2025-12-31"), ("31.12.25", "dmy", "2025-12-31"), ("3 abr. 2025", "dmy", "2025-04-03"),
    ("03 août 2025", "dmy", "2025-08-03"), ("1 juillet 2025", "dmy", "2025-07-01"), ("Apr 3, 2025", "dmy", "2025-04-03"),
    ("3 de marzo de 2025", "dmy", "2025-03-03"), ("5 März 2025", "dmy", "2025-03-05"), ("31/12/2025 23:59", "dmy", "2025-12-31")])
def test_fechas(texto, orden, iso):
    assert lee_fecha(texto, orden) == iso


@pytest.mark.parametrize("malo", ["31/02/2025", "13/13/2025", "hola", "31/12/1890", "1234,56", ""])
def test_fechas_que_no_lo_son(malo):
    with pytest.raises(ParseError):
        lee_fecha(malo, "dmy")


def test_el_orden_de_las_fechas_sale_de_la_columna_entera():
    assert orden_de_fechas(["01/31/2026", "02/01/2026"]) == ("mdy", True)
    assert orden_de_fechas(["01/02/2026", "13/02/2026"]) == ("dmy", True)
    assert orden_de_fechas(["01/02/2026", "02/02/2026", "03/02/2026", "01/03/2026", "02/03/2026"])[0] == "dmy"
    assert orden_de_fechas(["03/02/2026"]) == ("dmy", False)  # aquí no hay forma de saberlo: se pregunta


@pytest.mark.parametrize("texto,decimal,valor", [
    ("1.234,56 €", ",", 1234.56), ("-1,234.56", ".", -1234.56), ("(12.00)", ".", -12), ("12,00-", ",", -12), ("1 850,00", ",", 1850),
    ("1'234.50", ".", 1234.5), ("1,05,412.10", ".", 105412.1), ("12.00 DR", ".", -12), ("12.00 CR", ".", 12), ("EUR 5,00", ",", 5), ("\u22123,20", ",", -3.2),
    ("$5.00", ".", 5), ("5.00 USD", ".", 5), ("-R$ 1.234,50", ",", -1234.5), ("45,00 S", ",", -45), ("45,00 H", ",", 45), (",50", ",", .5), (12.345, ",", 12.35 if round(12.345, 2) == 12.35 else 12.34)])
def test_importes(texto, decimal, valor):
    assert lee_importe(texto, decimal) == valor


@pytest.mark.parametrize("texto,decimal", [("12,50", "."), ("12.50", ","), ("1.23.456", ","), ("1,05,41.10", "."), ("", ","), ("abc", ",")])
def test_un_importe_que_no_encaja_es_un_error_y_no_otra_cifra(texto, decimal):
    with pytest.raises(ParseError):
        lee_importe(texto, decimal)


def test_el_decimal_sale_de_la_columna_entera():
    assert decimal_de(["1,234", "12.50"]) == (".", True)
    assert decimal_de(["1.234", "12,5"]) == (",", True)
    assert decimal_de(["1,234", "2,345"])[1] is False
    assert decimal_de(["1.234.567", "5"]) == (",", True)


# ---------- bancos ----------

def test_banco_aleman():
    p, dudas, r, c = _lee(ALEMAN, "")
    assert not dudas and p.fecha == "dmy" and p.decimal == ","
    assert c == {"n": 3, "desde": "2026-02-24", "hasta": "2026-02-27", "ingresos": 2300.0, "gastos": 965.5, "con_saldo": 3, "descuadres": 0}
    assert set(r.df["account"]) == {"****0000"}  # del IBAN de arriba
    conceptos = list(r.df["concept"])
    assert conceptos[0] == "COMPRA EN SUPERMARKT ERFUNDEN BERLIN, EINKAUF 0815"
    assert conceptos[1] == "TRANSFERENCIA A FAVOR DE KLARA BEISPIEL, CONCEPTO MIETE MARZ"
    assert "KLARA" not in clean_concept(conceptos[1])  # el nombre no llega a la clave ni a ningún modelo
    assert clean_concept(conceptos[2]) == "NOMINA"


def test_banco_irlandes_con_cargos_y_abonos_aparte():
    p, dudas, r, c = _lee(IRLANDES)
    assert p.decimal == "." and {"cargo", "abono"} <= p.columnas.keys() and c["descuadres"] == 0
    assert list(r.df["amount"]) == [-12.5, 1050.0, -45.0]
    assert list(r.df["concept"]) == ["COMPRA EN INVENTED GROCER DUBLIN", "NOMINA MADE UP LTD", "RECIBO FAKE ENERGY"]


def test_banco_frances_con_los_cargos_ya_en_negativo():
    _, _, r, c = _lee(FRANCES)
    assert list(r.df["amount"]) == [-4.2, 1850.0, -60.1] and c["con_saldo"] == 0
    assert list(r.df["concept"]) == ["COMPRA EN BOULANGERIE IMAGINAIRE", "TRANSFERENCIA DE SOCIETE FICTIVE", "RECIBO ELECTRICITE INVENTEE"]


def test_neobanco_resta_la_comision_y_no_carga_lo_rechazado():
    p, _, r, c = _lee(NEOBANCO)
    assert p.columnas["fecha"] == 3  # la de cierre, no la de inicio
    assert r.descartadas == 1 and c["n"] == 3 and c["descuadres"] == 0
    assert list(r.df["amount"]) == [-3.2, -51.0, 30.0]


def test_signo_al_reves_lo_descubre_el_saldo():
    csv = b"Fecha;Concepto;Importe;Saldo\n03/02/2026;PAN;2,00;95,00\n02/02/2026;LUZ;3,00;97,00\n01/02/2026;ABONO;-50,00;100,00\n"
    p, _, r, c = _lee(csv)
    assert p.invertir and list(r.df["amount"]) == [-2.0, -3.0, 50.0] and c["descuadres"] == 0


def test_tarjeta_con_las_compras_en_positivo_se_pregunta():
    _, dudas, _, _ = _lee(b"Date,Description,Amount\n01/31/2026,SHOP,5.00\n01/30/2026,OTHER,7.25\n")
    assert dudas == ["signo"]


def test_sin_cabecera_y_sin_nombres_conocidos():
    p, _, r, c = _lee(b"01/02/2026,Pan inventado,-2.00,98.00\n02/02/2026,Luz inventada,-8.00,90.00\n28/02/2026,Abono raro,10.00,100.00\n")
    assert p.cabecera == [] and c["descuadres"] == 0 and list(r.df["amount"]) == [-2.0, -8.0, 10.0]


def test_xls_que_en_realidad_es_html():
    html = b"<html><table><tr><td>Fecha</td><td>Concepto</td><td>Importe</td></tr>" + b"".join(
        b"<tr><td>%d/02/2026</td><td>Pan &amp; leche</td><td>-1,50</td></tr>" % d for d in (13, 14)) + b"</table></html>"
    assert list(_lee(html)[2].df["concept"]) == ["PAN & LECHE"] * 2


def test_qif():
    qif = b"!Type:Bank\nD31/01'26\nT-1,234.50\nPTienda Inventada\nMnota\n^\nD30/01'26\nT20.00\nPAlguien\n^\n"
    _, _, r, _ = _lee(qif)
    assert list(r.df["amount"]) == [-1234.5, 20.0] and list(r.df["date"]) == ["2026-01-31", "2026-01-30"]


def test_la_moneda_sale_de_la_columna_del_titulo_o_del_formato():
    assert _lee(NEOBANCO.replace(b"EUR", b"USD"))[2].moneda == "USD"
    assert _lee(b"Date,Description,Amount (GBP)\n31/01/2026,SHOP,-5.00\n30/01/2026,OTHER,-7.25\n")[2].moneda == "GBP"
    assert lee_formato(CAMT.format(final="70.00", moneda="USD").replace("EUR", "USD").encode()).moneda == "USD"
    with pytest.raises(ParseError, match="KWD"):  # tres decimales: aún no
        lee_formato(CAMT.format(final="70.00", moneda="KWD").encode())
    with pytest.raises(ParseError, match="mezcla importes en EUR y USD"):
        lee_formato(CAMT.format(final="70.00", moneda="USD").encode())


def test_un_total_al_pie_no_es_un_movimiento_y_una_fecha_rota_es_un_error():
    base = b"Fecha;Concepto;Importe\n13/02/2026;PAN;-2,00\n12/02/2026;LUZ;-3,00\n"
    assert _lee(base + b"Total;;-5,00\n")[3]["n"] == 2
    filas = lee_tabla(base + b"32/02/2026;ROTA;-5,00\n")[1]
    p, _ = perfiles.propone(filas)
    with pytest.raises(ParseError, match="fila 4"):
        perfiles.aplica(filas, p, "x")


def test_ofx():
    r = lee_formato(OFX)
    assert set(r.df["account"]) == {"****4567"} and list(r.df["amount"]) == [-3.2, -40.0]
    assert list(r.df["concept"]) == ["COMPRA EN CAFE & INVENTADO", "RECIBO LUZ FICTICIA"]


def test_camt_comprueba_el_saldo_final_y_no_carga_lo_pendiente():
    r = lee_formato(CAMT.format(final="70.00", moneda="EUR").encode())
    assert list(r.df["amount"]) == [-30.0] and list(r.df["balance"]) == [70.0]
    assert r.df["concept"][0] == "TRANSFERENCIA A FAVOR DE KLARA BEISPIEL, CONCEPTO CENA"
    with pytest.raises(ParseError, match="saldo inicial al final"):
        lee_formato(CAMT.format(final="65.00", moneda="EUR").encode())
    with pytest.raises(ParseError):
        lee_formato(CAMT.format(final="70.00", moneda="EUR").replace("<Document", "<!DOCTYPE x><Document").encode())


def test_una_devolucion_y_un_concepto_que_ya_tiene_la_forma():
    assert clean_concept(forma_interna("Tienda Inventada", None, "Pago con tarjeta", 5.0)) == "DEVOLUCION TIENDA INVENTADA"
    assert forma_interna("Compra en Tienda Inventada", None, None, -5.0) == "COMPRA EN TIENDA INVENTADA"
    assert forma_interna("Postres Inventados", None, None, -5.0) == "POSTRES INVENTADOS"  # «POS» no es una palabra suelta


# ---------- cargar, aprender y deshacer ----------

@pytest.fixture
def conn(settings):
    c = repo.connect(settings.paths.db_path)
    yield c
    c.close()


def _confirma(conn, settings, nombre: str, content: bytes, cuenta: str = "prueba"):
    import hashlib

    p, _ = perfiles.propone(lee_tabla(content)[1])
    perfiles.guarda(conn, hashlib.sha256(content).hexdigest(), p.model_copy(update={"cuenta": cuenta}), cuenta)
    (settings.paths.excel_dir / nombre).write_bytes(content)
    return {o.filename: o for o in ingest_directory(settings.paths.excel_dir, conn, settings)}


def _n(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]


def test_el_siguiente_extracto_del_mismo_banco_ya_se_reconoce(conn, settings):
    with pytest.raises(HeaderError):
        leer_extracto(IRLANDES, settings.profiles, conn)
    assert _confirma(conn, settings, "feb.csv", IRLANDES)["feb.csv"].rows_new == 3
    # el nombre del comercio está desde que entra: sin él, el Resumen fallaba tras `moooney ingest`
    assert not conn.execute("SELECT COUNT(*) FROM transactions WHERE concept_clean IS NULL").fetchone()[0]
    marzo = IRLANDES.replace(b"/02/2026", b"/03/2026")
    (settings.paths.excel_dir / "mar.csv").write_bytes(marzo)
    o = {o.filename: o for o in ingest_directory(settings.paths.excel_dir, conn, settings)}
    assert o["mar.csv"].rows_new == 3 and o["feb.csv"].skipped and _n(conn) == 6


def test_la_misma_cuenta_con_saldo_y_sin_saldo_no_duplica(conn, settings):
    sin = b"Transaction Date,Description,Amount\n03/02/2026,GROCER,-12.50\n02/02/2026,SALARY,1050.00\n14/02/2026,NEW,-1.00\n"
    _confirma(conn, settings, "con.csv", IRLANDES)
    assert _confirma(conn, settings, "sin.csv", sin)["sin.csv"].rows_new == 1
    assert _n(conn) == 4


def test_y_en_el_otro_orden_tampoco_pero_dos_iguales_del_mismo_dia_entran(conn, settings):
    sin = b"Transaction Date,Description,Amount\n14/02/2026,COFFEE,-1.00\n13/02/2026,BREAD,-2.00\n"
    con = (b"Transaction Date,Description,Amount,Balance\n14/02/2026,COFFEE,-1.00,96.00\n14/02/2026,COFFEE,-1.00,97.00\n"
           b"13/02/2026,BREAD,-2.00,98.00\n")
    _confirma(conn, settings, "sin.csv", sin)
    assert _confirma(conn, settings, "con.csv", con)["con.csv"].rows_new == 1  # el segundo café, y solo ese
    assert _n(conn) == 3


def test_deshacer_quita_lo_suyo_y_devuelve_lo_compartido(conn, settings):
    primero = _confirma(conn, settings, "a.csv", IRLANDES)["a.csv"]
    segundo = IRLANDES + b"28/01/2026,EARLIER,5.00,,95.00\n"
    assert primero.rows_new == 3 and _confirma(conn, settings, "b.csv", segundo)["b.csv"].rows_new == 1
    antes = sorted(tuple(r) for r in conn.execute("SELECT date, amount, balance, account FROM transactions"))
    uno = conn.execute("SELECT id FROM imports WHERE filename = 'a.csv'").fetchone()[0]
    quitados, vuelven, perdidos = undo_import(conn, settings, uno)
    assert (quitados, vuelven, perdidos) == (3, 3, [])
    assert sorted(tuple(r) for r in conn.execute("SELECT date, amount, balance, account FROM transactions")) == antes
    assert not (settings.paths.excel_dir / "a.csv").exists()
    [(dos,)] = conn.execute("SELECT id FROM imports").fetchall()
    assert undo_import(conn, settings, dos)[:2] == (4, 0) and _n(conn) == 0
    assert not list(settings.paths.clean_dir.glob("*.csv"))


def test_deshacer_avisa_si_falta_el_otro_extracto(conn, settings):
    _confirma(conn, settings, "a.csv", IRLANDES)
    _confirma(conn, settings, "b.csv", IRLANDES + b"28/01/2026,EARLIER,5.00,,95.00\n")
    (settings.paths.excel_dir / "b.csv").unlink()
    uno = conn.execute("SELECT id FROM imports WHERE filename = 'a.csv'").fetchone()[0]
    assert undo_import(conn, settings, uno)[2] == ["b.csv"]


def test_lo_que_se_comparte_no_lleva_datos():
    p, _ = perfiles.propone(lee_tabla(ALEMAN)[1])
    texto = perfiles.compartible(p.model_copy(update={"banco": "Banco Inventado", "cuenta": "la de casa", "cabecera": ["saldo a 20260101"]}))
    assert "Banco Inventado" in texto and "casa" not in texto and "2026" not in texto


# ---------- web ----------

@pytest.fixture
def web(tmp_path, monkeypatch):
    import shutil

    import yaml

    from tests.conftest import REPO_ROOT, make_settings

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    s = make_settings(tmp_path)
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    ruta = tmp_path / "config" / "settings.yaml"
    ruta.write_text(yaml.safe_dump(s.model_dump(mode="json")), encoding="utf-8")
    s.paths.excel_dir.mkdir(exist_ok=True)
    with TestClient(create_app(ruta), follow_redirects=False) as c:
        yield c, s


def _espera(c):
    for _ in range(200):
        if "running" not in c.get("/pipeline/jobs/current").text:
            return
        time.sleep(0.05)
    raise AssertionError("el trabajo no termina")


def _formulario(texto: str) -> dict:
    """Lo que mandaría el navegador sin tocar nada."""
    import re

    datos = {n: v for n, v in re.findall(r'<input[^>]*name="(\w+)"[^>]*value="([^"]*)"', texto)}
    for nombre, opciones in re.findall(r'<select name="(\w+)"[^>]*>(.*?)</select>', texto, re.S):
        valores = re.findall(r'<option value="([^"]*)"( selected)?', opciones.replace("  selected", " selected"))
        datos[nombre] = next((v for v, s in valores if s), valores[0][0])
    return datos


def test_el_manifiesto_acepta_todos_los_extractos():
    import json

    from moooney.ingest.detect import EXCEL_SUFFIXES
    from tests.conftest import REPO_ROOT

    manifiesto = json.loads((REPO_ROOT / "src/moooney/web/static/manifest.webmanifest").read_text(encoding="utf-8"))
    aceptados = manifiesto["share_target"]["params"]["files"][0]["accept"]
    assert EXCEL_SUFFIXES <= set(aceptados)
    tipos_mime = {
        "text/csv",
        "text/comma-separated-values",
        "text/xml",
        "application/xml",
        "application/x-ofx",
        "application/ofx",
        "application/vnd.intu.qfx",
        "application/qif",
        "application/x-qif",
    }
    assert tipos_mime <= set(aceptados)
    assert "text/plain" not in aceptados


def test_web_compartir_csv_desde_el_movil(web):
    import hashlib

    c, s = web
    r = c.post("/share", files=[("files", ("compartido.csv", IRLANDES, "text/csv"))])
    assert r.status_code == 303 and r.headers["location"] == "/pipeline"
    destino = "/pipeline/banco/" + hashlib.sha256(IRLANDES).hexdigest()
    pagina = c.get(r.headers["location"])
    assert pagina.status_code == 200 and destino in pagina.text
    vista = c.get(destino)
    assert vista.status_code == 200 and "Los saldos cuadran" in vista.text
    assert not list(s.paths.excel_dir.glob("*.csv"))
    datos = _formulario(vista.text)
    assert c.post(destino, data={**datos, "banco": "Banco Inventado", "cuenta": "Irlanda"}).status_code == 303
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert _n(conn) == 3
        assert sorted(a for (a,) in conn.execute("SELECT amount FROM transactions")) == [-45.0, -12.5, 1050.0]
        assert {a for (a,) in conn.execute("SELECT account FROM transactions")} == {"Irlanda"}


def test_web_nada_entra_hasta_confirmar_y_despues_se_puede_deshacer(web):
    c, s = web
    r = c.post("/pipeline/upload", files=[("files", ("feb.csv", IRLANDES, "text/csv"))])
    destino = r.headers["HX-Redirect"]
    assert "banco que aún no conozco" in r.text and not list(s.paths.excel_dir.glob("*.csv"))
    pagina = c.get(destino).text
    assert "Los saldos cuadran" in pagina and "POS INVENTED GROCER DUBLIN" in pagina  # como lo pone el banco
    datos = _formulario(pagina)
    assert datos["decimal"] == "." and datos["col_cargo"] == "2"
    # con las columnas cambiadas los saldos no cuadran, y así no se puede importar
    al_reves = {**datos, "col_cargo": "3", "col_abono": "2", "cuenta": "Irlanda"}
    assert "Los saldos no cuadran" in c.post(destino + "/vista", data=al_reves).text
    assert c.post(destino, data=al_reves).status_code == 200 and not list(s.paths.excel_dir.glob("*.csv"))
    assert "Falta el nombre de la cuenta" in c.post(destino, data={**datos, "cuenta": " "}).text

    r = c.post(destino, data={**datos, "banco": "Banco Inventado", "cuenta": "Irlanda"})
    assert r.status_code == 303
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert _n(conn) == 3 and {a for (a,) in conn.execute("SELECT account FROM transactions")} == {"Irlanda"}
        [(imp,)] = conn.execute("SELECT id FROM imports").fetchall()
    pagina = c.get("/pipeline").text
    assert "Banco Inventado" in pagina and f"/pipeline/imports/{imp}/undo" in pagina
    # el siguiente, ya aprendido, se confirma con un clic porque el fichero no dice de qué cuenta es
    r = c.post("/pipeline/upload", files=[("files", ("mar.csv", IRLANDES.replace(b"/02/", b"/03/"), "text/csv"))])
    assert _formulario(c.get(r.headers["HX-Redirect"]).text)["cuenta"] == "Irlanda"
    assert c.post(r.headers["HX-Redirect"] + "/descartar").status_code == 303
    assert c.get(r.headers["HX-Redirect"]).status_code == 404

    c.post(f"/pipeline/imports/{imp}/undo")
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert _n(conn) == 0
    assert list(s.paths.backups_dir.glob("*antes-de-deshacer*"))


def test_web_un_iban_entero_como_nombre_de_cuenta_no_se_guarda(web):
    c, s = web
    destino = c.post("/pipeline/upload", files=[("files", ("a.csv", IRLANDES, "text/csv"))]).headers["HX-Redirect"]
    datos = {**_formulario(c.get(destino).text), "cuenta": "DE00 0000 0000 0000 0000 00"}
    c.post(destino, data=datos)
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert {a for (a,) in conn.execute("SELECT account FROM transactions")} == {"****0000"}


def test_web_ofx_entra_directo_y_un_excel_ajeno_con_titulos_del_santander_se_confirma(web, tmp_path):
    c, s = web
    assert "HX-Redirect" not in c.post("/pipeline/upload", files=[("files", ("b.ofx", OFX, "x"))]).headers
    _espera(c)
    ajeno = make_santander_xlsx(tmp_path / "ajeno.xlsx", iban=None).read_bytes()
    assert "HX-Redirect" in c.post("/pipeline/upload", files=[("files", ("ajeno.xlsx", ajeno, "x"))]).headers
    with repo.connect(s.paths.db_path) as conn:
        assert _n(conn) == 2


def test_la_ruta_del_extracto_no_sale_de_su_carpeta(web):
    c, _ = web
    for malo in ("..%2f..%2fetc%2fpasswd", "a" * 64, "*" * 64):
        assert c.get(f"/pipeline/banco/{malo}").status_code == 404


def test_hoy_es_razonable():
    assert lee_fecha(date.today().isoformat(), "dmy") == date.today().isoformat()


# ---------- extractos al azar ----------

def _al_azar(rnd) -> tuple[bytes, list, bool]:
    """Un extracto inventado con el formato de un banco inventado: (fichero, [(fecha, importe)], si trae saldo)."""
    from datetime import timedelta

    dec = rnd.choice(",.")
    miles = rnd.choice(["", "." if dec == "," else ",", " "])
    sep = rnd.choice([";", "\t"] if dec == "," else [";", ",", "\t"])
    forma = rnd.choice(["%d/%m/%Y", "%d.%m.%y", "%Y-%m-%d", "%m/%d/%Y", "%d-%m-%Y", "%Y%m%d"])
    con_saldo, partido, al_reves = rnd.random() < .6, rnd.random() < .3, rnd.random() < .2
    dia, saldo, movs = date(2025, 1, 1) + timedelta(days=rnd.randrange(300)), rnd.randrange(-50000, 900000), []
    for _ in range(rnd.choice([3, 5, 12, 60])):
        dia += timedelta(days=rnd.choice([0, 0, 1, 2, 5]))
        cts = rnd.choice([-1, -1, -1, 1]) * rnd.choice([rnd.randrange(1, 9000), rnd.randrange(1, 400) * 100, rnd.randrange(100000, 300000)])
        saldo += cts
        movs.append((dia, cts, saldo))
    if rnd.random() < .5:
        movs.reverse()

    def num(c: int) -> str:
        entero = f"{abs(c) // 100:,}".replace(",", miles)
        t = f"{'-' if c < 0 else ''}{entero}{dec}{abs(c) % 100:02d}"
        return f'"{t}"' if sep in t else t

    cab = ["Date", "Description"] + (["Debit", "Credit"] if partido else ["Amount"]) + (["Balance"] if con_saldo else [])
    lineas = [sep.join(cab)]
    for n, (d, c, s) in enumerate(movs):
        importe = ([num(-c), ""] if c < 0 else ["", num(c)]) if partido else [num(-c if al_reves else c)]
        lineas.append(sep.join([d.strftime(forma), f"Tienda {n}", *importe] + ([num(s)] if con_saldo else [])))
    return "\n".join(lineas).encode(), [(d.isoformat(), c / 100) for d, c, _ in movs], al_reves and not partido and not con_saldo


@pytest.mark.parametrize("semilla", range(8))
def test_al_azar_o_se_lee_bien_o_se_avisa(semilla):
    """Lo único que no puede pasar es leer otra cosa sin decirlo."""
    import random

    rnd = random.Random(semilla)
    bien = 0
    for _ in range(60):
        fichero, esperado, indetectable = _al_azar(rnd)
        try:
            _, dudas, r, c = _lee(fichero)
        except ParseError:
            continue
        leido = list(zip(r.df["date"], r.df["amount"], strict=True))
        if leido == esperado:
            bien += 1
        elif not dudas and not c["descuadres"]:
            assert indetectable, (fichero.decode(), leido)  # signo al revés sin saldo: la página pide mirarlo
    print(f"semilla {semilla}: {bien} de 60 leídos igual que se escribieron")  # con `pytest -s`: docs/RELIABILITY.md
    assert bien >= 45


def test_web_el_primer_extracto_ya_se_categoriza(web):
    """Con la base vacía se enseña la demo, y el primer extracto se quedaba sin categorizar ni avisos hasta pulsar un botón."""
    c, s = web
    destino = c.post("/pipeline/upload", files=[("files", ("a.csv", IRLANDES.replace(b"INVENTED GROCER", b"LIDL"), "text/csv"))]).headers["HX-Redirect"]
    c.post(destino, data={**_formulario(c.get(destino).text), "cuenta": "Irlanda"})
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert "Alimentacion" in {cat for (cat,) in conn.execute("SELECT category FROM transactions")}

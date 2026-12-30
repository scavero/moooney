"""Un extracto inventado con la forma de cada banco: sus columnas, su manera de escribir fechas, importes y signos, y su codificación.

Ninguna línea es de un extracto real. Para que moooney lea otro banco, añade aquí el suyo, inventado, con lo que tiene que salir.
"""

import pytest

from moooney.ingest import valores
from moooney.ingest.formatos import lee_formato
from moooney.ingest.leer import leer_extracto
from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import ParseError
from moooney.ingest.perfil import aplica, comprueba, propone
from moooney.ingest.tablas import lee_tabla

# banco: (codificación, extracto, importes, primer concepto)
TABLAS = {
    "commerzbank": ("utf-8-sig", """Buchungstag;Wertstellung;Umsatzart;Buchungstext;Betrag;Währung;Auftraggeberkonto;Bankleitzahl Auftraggeberkonto;IBAN Auftraggeberkonto
23.02.2026;23.02.2026;Lastschrift;"Kartenzahlung TIENDA INVENTADA//Berlin 2026-02-22";-17,22;EUR;000000000;00000000;DE00000000000000000000
24.02.2026;24.02.2026;Gutschrift;"Persona Inventada Miete";1.200,00;EUR;000000000;00000000;DE00000000000000000000
""", [-17.22, 1200], "COMPRA EN TIENDA INVENTADA//BERLIN 2026-02-22"),
    "knab": ("utf-8", """KNAB EXPORT;;;;;;;;;;;;;;;;
Rekeningnummer;Transactiedatum;Valutacode;CreditDebet;Bedrag;Tegenrekeningnummer;Tegenrekeninghouder;Valutadatum;Betaalwijze;Omschrijving;Boekdatum;
"NL00KNAB0000000000";"21-06-2026";"EUR";"D";"827,75";"NL00ABCD0000000001";"Persona Inventada";"21-06-2026";"Overboeking";"Huur";"21-06-2026";
"NL00KNAB0000000000";"20-06-2026";"EUR";"C";"7,02";"";"Knab";"20-06-2026";"Rente";"Rente";"20-06-2026";
""", [-827.75, 7.02], "TRANSFERENCIA A FAVOR DE PERSONA INVENTADA, CONCEPTO HUUR"),
    "rabobank": ("cp1252", """"IBAN/BBAN","Munt","BIC","Volgnr","Datum","Rentedatum","Bedrag","Saldo na trn","Naam tegenpartij","Omschrijving-1","Omschrijving-2"
"NL00RABO0000000000","EUR","RABONL2U","000000000000000001","2026-03-01","2026-03-01","-37,49","+957,28","Winkel Verzonnen","Café",""
"NL00RABO0000000000","EUR","RABONL2U","000000000000000002","2026-03-04","2026-03-04","+50,00","+1007,28","Persona Inventada","Cadeau",""
""", [-37.49, 50], "WINKEL VERZONNEN, CAFE"),
    "bank of ireland": ("utf-8", """Date,Details,Debit,Credit,Balance
21/09/2026,POS20SEP TIENDA,12.50,,
21/09/2026,POS20SEP CAFE,2.50,,185.00
22/09/2026,SUELDO INVENTADO,,1000.00,
22/09/2026,RECIBO INVENTADO,85.00,,1100.00
23/09/2026,CAFE,1.00,,1099.00
""", [-12.5, -2.5, 1000, -85, -1], "COMPRA EN TIENDA"),
    "swedbank en estonia": ("utf-8", """"Kliendi konto";"Reatüüp";"Kuupäev";"Saaja/Maksja";"Selgitus";"Summa";"Valuuta";"Deebet/Kreedit"
"EE000000000000000000";"10";"01.10.2026";"";"Algsaldo";"100,00";"EUR";"K"
"EE000000000000000000";"20";"01.10.2026";"POOD";"Ostukaart";"15,31";"EUR";"D"
"EE000000000000000000";"20";"02.10.2026";"PERSONA INVENTADA";"Palk";"900,00";"EUR";"K"
"EE000000000000000000";"82";"02.10.2026";"";"Käive";"915,31";"EUR";"K"
""", [-15.31, 900], "POOD, OSTUKAART"),
    "eslovaquia en su codificación": ("cp1250", """Dátum zaúčtovania;Suma;Mena;Popis;Názov protiúčtu;Zostatok
23.02.2026;-12,30;EUR;Káva;Kaviareň Vymyslená;87,70
24.02.2026;-7,70;EUR;Večera;Reštaurácia Vymyslená;80,00
25.02.2026;20,00;EUR;Darček;Osoba Vymyslená;100,00
""", [-12.3, -7.7, 20], "KAVIAREN VYMYSLENA, KAVA"),
    "bulgaria": ("cp1251", """Дата;Основание;Дебит;Кредит;Салдо;Валута
23.02.2026;Магазин;12,30;;87,70;EUR
24.02.2026;Заплата;;800,00;887,70;EUR
25.02.2026;Наем;400,00;;487,70;EUR
""", [-12.3, 800, -400], None),
    "grecia": ("cp1253", """Ημερομηνία;Περιγραφή;Ποσό;Πρόσημο ποσού;Υπόλοιπο
23/02/2026;ΚΑΤΑΣΤΗΜΑ;12,30;Χ;87,70
24/02/2026;ΜΙΣΘΟΣ;800,00;Π;887,70
25/02/2026;ΕΝΟΙΚΙΟ;400,00;Χ;487,70
""", [-12.3, 800, -400], None),
    "finlandia": ("utf-8", """Kirjauspäivä;Arvopäivä;Määrä EUROA;Laji;Saaja/Maksaja;Viesti
23.2.2026;23.2.2026;-12,30;162;KAUPPA KEKSITTY;Ostos
24.2.2026;24.2.2026;900,00;588;TYÖNANTAJA KEKSITTY;Palkka
""", [-12.3, 900], "KAUPPA KEKSITTY, OSTOS"),
    "otp, con un identificador que empieza por la fecha": ("utf-8", """Banki azonosító;Könyvelés dátuma;Összeg;Devizanem;Közlemény;Partner neve
20260102123456789;2026.01.02.;-1200;EUR;Vásárlás;Bolt Kitalált
20260103123456789;2026.01.05.;5000;EUR;Fizetés;Cég Kitalált
""", [-1200, 5000], "BOLT KITALALT, VASARLAS"),
    "debe y haber sin cabecera": ("utf-8", """23.02.2026;TIENDA INVENTADA;12,30;D
24.02.2026;SUELDO INVENTADO;900,00;C
25.02.2026;CAFE INVENTADO;1,30;D
""", [-12.3, 900, -1.3], "TIENDA INVENTADA"),
    "mint, con el signo en la columna del tipo": ("utf-8", """"Date","Description","Amount","Transaction Type","Category"
"2/28/2026","Tienda Inventada","29.99","debit","Shopping"
"2/27/2026","Sueldo Inventado","900.00","credit","Income"
""", [-29.99, 900], "TIENDA INVENTADA"),
    "ocbc, con el concepto en dos líneas": ("utf-8", """Account details for:,Cuenta 000-000000-000
Available Balance,"1,000.00"

Transaction History
Transaction date,Value date,Description,Withdrawals (EUR),Deposits (EUR)
18/04/2026,18/04/2026,DEBIT PURCHASE,6.66,
,,TIENDA INVENTADA
17/04/2026,17/04/2026,GIRO,,50.00
,,PERSONA INVENTADA
""", [-6.66, 50], "DEBIT PURCHASE TIENDA INVENTADA"),
    "schwab, con avisos entre la cabecera y los movimientos": ("utf-8", """Transactions for Checking account as of 12/23/2026
"Date","Type","Check #","Description","Withdrawal (-)","Deposit (+)","RunningBalance"
"Posted Transactions"
"12/22/2026","ACH","","Sueldo Inventado","","900.00","950.00"
"12/21/2026","VISA","","Tienda Inventada","10.00","","50.00"
""", [900, -10], "SUELDO INVENTADO"),
    "paypal, con el neto": ("utf-8", """"Date","Name","Type","Status","Currency","Gross","Fee","Net","Balance"
"2/27/2026","Persona Inventada","General Payment","Completed","EUR","100.00","-3.00","97.00","97.00"
"2/28/2026","Tienda Inventada","Express Checkout Payment","Completed","EUR","-20.00","0.00","-20.00","77.00"
""", [97, -20], "PERSONA INVENTADA"),
    "targobank, cargos y abonos sin cabecera": ("cp1252", """13.01.2026;Lastschrift   Laden Erfunden;-57,24;;;
20.01.2026;Kartenzahlung   Café Erfunden;-124,00;;;
29.01.2026;Gutschrift   Firma Erfunden;;3165,03;;
""", [-57.24, -124, 3165.03], "RECIBO LADEN ERFUNDEN"),
    "sns, el signo dice cuál de las dos es el importe": ("utf-8", """10-12-2026,0000000000,winkel,EUR,1061.53,EUR,-34.55,'factuur verzonnen'
11-12-2026,0000000000,werkgever,EUR,1061.53,EUR,99.28,'salaris verzonnen'
""", [-34.55, 99.28], None),
    "alpha, con una portada separada de otra manera": ("utf-8", """Αριθμός,**** 0000
Περίοδος,01/12/2026 - 15/12/2026

Ημ/νία;Αιτιολογία;Ποσό;Πρόσημο ποσού
14/12/2026;ΑΓΟΡΑ;45,30;Χ
13/12/2026;ΜΙΣΘΟΣ;500,00;Π
""", [-45.3, 500], None),
    "ucrania, con una letra latina en la cabecera y rayas en los huecos": ("utf-8", """Дата i час операції,Деталі операції,Сума в валюті картки (EUR),Сума комісій (EUR),Залишок після операції
14.12.2026 05:27:35,Відсотки,19.32,—,119.32
15.12.2026 15:46:23,Кава,-9.32,—,110.00
""", [19.32, -9.32], None),
    "nombres con guiones bajos": ("utf-8", """date,payment_ref,amount_eur,transaction_type
2026-11-03,TIENDA INVENTADA,-25.00,03 DOMICILIADOS - LETRAS - PAGOS POR SU CUENTA
2026-11-15,CLIENTE INVENTADO,100.00,02 ABONARES - ENTREGAS - INGRESOS
""", [-25, 100], "RECIBO TIENDA INVENTADA"),
    "una columna vacía delante": ("utf-8", """\tnull,14/12/2026,00-00-00,-22.22,compra,TIENDA INVENTADA, S.A.   1
\tnull,13/12/2026,00-00-00,50.00,abono,PERSONA INVENTADA   2
""", [-22.22, 50], None),
}


@pytest.mark.parametrize("banco", TABLAS)
def test_se_lee_bien_a_la_primera(banco):
    codificacion, extracto, importes, concepto = TABLAS[banco]
    _, filas = lee_tabla(extracto.encode(codificacion))
    p, _ = propone(filas)
    r = aplica(filas, p, "cuenta")
    assert list(r.df["amount"]) == importes
    assert concepto is None or r.df["concept"].iloc[0] == concepto
    assert comprueba(r.movs)["descuadres"] == 0


def test_el_saldo_se_encuentra_aunque_se_llame_de_otra_manera():
    filas = lee_tabla(b"Date,Description,Amount,Cash (whatever)\n1/12/2026,A,-10.00,90.00\n2/12/2026,B,-15.00,75.00\n14/12/2026,C,5.00,80.00\n")[1]
    assert propone(filas)[0].columnas["saldo"] == 3
    filas[2] = (*filas[2][:3], "76.00")
    assert "saldo" not in propone(filas)[0].columnas


def test_un_saldo_que_no_sale_se_ve_aunque_no_este_en_todas_las_filas():
    _, extracto, _, _ = TABLAS["bank of ireland"]
    _, filas = lee_tabla(extracto.replace("85.00,,1100.00", "58.00,,1100.00").encode())
    assert comprueba(aplica(filas, propone(filas)[0], "cuenta").movs)["descuadres"] == 1


def test_una_pagina_web_guardada_no_rompe_nada():
    html = "<table><tr><td>menú<table><tr>suelto<td>1</td></tr></table>fuera</td></tr></table>"
    with pytest.raises(ParseError):
        propone(lee_tabla(html.encode())[1])


def test_la_moneda_escrita_en_la_celda_se_dice():
    filas = lee_tabla(b"Date,Description,Amount\n12-Dec-2026,TIENDA,\"\xc2\xa31,183.23\"\n11-Dec-2026,CAFE,\xc2\xa35.00\n")[1]
    assert aplica(filas, propone(filas)[0], "cuenta").moneda == "GBP"
    escritas = {"12,50 €": "EUR", "5 EUR": "EUR", "Kredit": None, "$5": "$", "US$ 5": "USD", "R$5": "BRL", "120 kr": "kr", "15 zł": "PLN", "1,234.50": None}
    assert {t: valores.moneda_escrita(t) for t in escritas} == escritas


# ---------- MT940 ----------

MT940 = {
    "alemania": ("""{1:F01XXXXDEFFAXXX0000000000}{2:I940XXXXDEFFXXXXN}{4:
:20:STARTUMS
:25:00000000/0001234567
:28C:1/1
:60F:C261230EUR1000,00
:61:2612310102CR250,00NTRFNONREF//REF1
:86:166?00GUTSCHRIFT?100599?20EREF+INV-1?21SVWZ+RECHNUNG INVENTADA
?2277 DANKE?30XXXXDEFF?31DE00000000000000000000?32FIRMA INVENTADA GMBH
:61:270102D99,95NDDTNONREF//REF2
:86:105?00LASTSCHRIFT?20SVWZ+ABO JANUAR?32TELECOM INVENTADA
:62F:C270102EUR1150,05
-}
""", [("2027-01-02", 250, "TRANSFERENCIA DE FIRMA INVENTADA GMBH, CONCEPTO RECHNUNG INVENTADA77 DANKE"),
        ("2027-01-02", -99.95, "RECIBO TELECOM INVENTADA, ABO JANUAR")]),
    "países bajos": (""":20:0000000000
:25:NL00ABCD0001234567 EUR
:28C:160/1
:60F:C260608EUR100,
:61:2606080608D20,5NTRFNONREF
:86:/TRTP/SEPA OVERBOEKING/IBAN/NL00ABCD0000000000/BIC/XXXXNL2A/NAME/WINKEL VER
ZONNEN/REMI/USTD//Factuur 7/EREF/NOTPROVIDED
:61:2606080608RD5,00NMSCNONREF
:86:Terugboeking winkel
:62F:C260608EUR84,50
-
:20:0000000000
:25:NL00ABCD0001234567 EUR
:28C:161/1
:60F:C260608EUR84,50
:62F:C260609EUR84,50
-
""", [("2026-06-08", -20.5, "TRANSFERENCIA A FAVOR DE WINKEL VERZONNEN, CONCEPTO FACTUUR 7"), ("2026-06-08", 5, "TERUGBOEKING WINKEL")]),
}


@pytest.mark.parametrize("pais", MT940)
def test_mt940(pais):
    extracto, movs = MT940[pais]
    r = lee_formato(extracto.replace("\n", "\r\n").encode())
    assert r.bank == "mt940" and set(r.df["account"]) == {"****4567"}
    assert list(zip(r.df["date"], r.df["amount"], r.df["concept"], strict=True)) == movs
    assert comprueba(r.movs)["descuadres"] == 0 and r.df["balance"].notna().all()


def test_mt940_que_no_cuadra_se_rechaza():
    with pytest.raises(ParseError, match="saldo inicial"):
        lee_formato(MT940["países bajos"][0].replace("D20,5", "D20,6").encode())
    assert lee_formato(MT940["países bajos"][0].replace("EUR", "CHF").encode()).moneda == "CHF"


def test_mt940_entra_por_la_puerta_de_siempre():
    assert len(leer_extracto(MT940["alemania"][0].encode(), [], None).df) == 2


# ---------- Norma 43 ----------

def _n43(*movs, cuenta="0001234567", inicial=100000, final=None, n=None, divisa="978"):
    """Una cuenta inventada: movs = (AAMMDD, concepto común, céntimos con signo, concepto)."""
    debe, haber = [-m[2] for m in movs if m[2] < 0], [m[2] for m in movs if m[2] > 0]
    final = inicial + sum(m[2] for m in movs) if final is None else final
    lineas = [f"1100000000{cuenta}2612012612312{inicial:014d}{divisa}3EMPRESA INVENTADA"]
    for dia, comun, v, texto in movs:
        lineas += [f"22    0000{dia}{dia}{comun}000{1 if v < 0 else 2}{abs(v):014d}{0:010d}", f"2301{texto}"]
    lineas.append(f"3300000000{cuenta}{len(debe) if n is None else n:05d}{sum(debe):014d}{len(haber):05d}{sum(haber):014d}"
                  f"{1 if final < 0 else 2}{abs(final):014d}{divisa}")
    return "\n".join(x.ljust(80) for x in lineas) + "\n"


N43 = _n43(("261203", "03", -4550, "RECIBO LUZ INVENTADA"), ("261204", "12", -1000, "CAFETERIA DE LA MAÑANA INVENTADA EN LA PLAZA MAYOR"),
           ("261205", "04", 25000, "TRANSFERENC. DE CLIENTE INVENTADO"), ("261206", "11", -120000, "OFICINA 0000"))


@pytest.mark.parametrize("contenido", [
    N43.encode("cp1252"), N43.encode("cp850"), N43.encode("utf-8-sig"), N43.replace("\n", "").encode("cp1252"),
    "\r\n".join(x.rstrip() for x in N43.splitlines()).encode("cp1252"),
], ids=["windows", "ms-dos", "utf-8", "sin saltos de línea", "sin relleno"])
def test_norma43(contenido):
    r = leer_extracto(contenido, [], None)
    assert r.bank == "norma43" and set(r.df["account"]) == {"****4567"}
    assert list(zip(r.df["date"], r.df["amount"], r.df["balance"], r.df["concept"], strict=True)) == [
        ("2026-12-03", -45.5, 954.5, "RECIBO LUZ INVENTADA"),
        ("2026-12-04", -10, 944.5, "COMPRA EN CAFETERIA DE LA MANANA INVENTADA EN LA PLAZA MAYOR"),
        ("2026-12-05", 250, 1194.5, "TRANSFERENCIA DE CLIENTE INVENTADO"),
        ("2026-12-06", -1200, -5.5, "RETIRADA DE EFECTIVO EN CAJERO OFICINA 0000")]


def test_norma43_con_varias_cuentas():
    uno, otro = _n43(("261203", "03", -4550, "RECIBO LUZ")), _n43(("261204", "02", 700, "INGRESO"), cuenta="0007654321", inicial=0)
    r = lee_formato((uno + otro + "88" + "9" * 18 + "000008").encode())
    assert dict(zip(r.df["account"], r.df["amount"], strict=True)) == {"****4567": -45.5, "****4321": 7}


@pytest.mark.parametrize("cambio,motivo", [
    ({"final": 1}, "saldo inicial"), ({"n": 2}, "no están todos"), ({"divisa": "999"}, "999"),
])
def test_norma43_que_no_cuadra_se_rechaza(cambio, motivo):
    with pytest.raises(ParseError, match=motivo):
        lee_formato(_n43(("261203", "03", -4550, "RECIBO LUZ"), **cambio).encode())


def test_norma43_cortado_se_rechaza():
    with pytest.raises(ParseError, match="cortado"):
        lee_formato(N43[:N43.index("\n33")].encode("cp1252"))


def test_lo_que_no_es_un_extracto_dice_que_es():
    with pytest.raises(ParseError, match="MT942"):
        lee_formato(b":20:STARTUMS\n:25:00000000/0001234567\n:34F:EUR0,\n:61:2612310102C1,00NTRFNONREF\n")
    with pytest.raises(ParseError, match="CAMT.053"):
        lee_formato(b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.04"><BkToCstmrDbtCdtNtfctn/></Document>')
    with pytest.raises(ParseError, match="inversi"):
        lee_formato(b"OFXHEADER:100\n<OFX><INVSTMTMSGSRSV1><INVSTMTRS></INVSTMTRS></INVSTMTMSGSRSV1></OFX>")


# ---------- conceptos ----------

@pytest.mark.parametrize("concepto,nombre,sale", [
    ("TIENDA INVENTADA BURDEOS", "130726 CB****1234", "COMPRA EN TIENDA INVENTADA BURDEOS"),  # la tarjeta en el sitio del nombre
    ("REF 0001", "PRLV SEPA LUZ INVENTADA", "RECIBO LUZ INVENTADA, REF 0001"),
    ("RESTAURANTE INVENTADO MADRID", "RESTAURANTE INVEN", "RESTAURANTE INVENTADO MADRID"),  # el nombre se queda corto
    ("NUBE INVENTADA, FACTURA 7", "NUBE INVENTADA", "NUBE INVENTADA, FACTURA 7"),
    ("REGALO", "CARD FACTORY", "CARD FACTORY, REGALO"),  # una tienda que empieza por una de esas palabras
])
def test_nombre_y_concepto_no_se_pisan(concepto, nombre, sale):
    assert forma_interna(concepto, nombre, None, -5.0) == sale


def test_cash_a_secas_no_es_un_cajero():
    assert forma_interna("Fondo Inventado", None, "Cash", -5.0) == "FONDO INVENTADO"

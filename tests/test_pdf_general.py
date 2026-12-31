"""PDF de cualquier banco: disposiciones de varios países, todas inventadas y dibujadas al vuelo, con lo que tiene que salir escrito a mano."""

import re
import sys
import time
import zlib
from datetime import date

import pytest

from moooney.db import repo
from moooney.ingest import letras_pdf, tabla_pdf
from moooney.ingest import perfil as perfiles
from moooney.ingest.parse_santander import ParseError
from moooney.ingest.tablas import lee_tabla
from tests.test_bancos import _espera, _formulario, web  # noqa: F401

# lo que ocupa cada letra en Helvetica, en milésimas
ANCHO = {c: n for n, cs in {222: "ijl", 278: "ft,. '/:I", 333: "r-()", 500: "ckszvxyJ", 556: "abdeghnopquL0123456789€£$", 611: "FTZ",
                            667: "ABEKPSVXY", 722: "wCDHNRU", 778: "GOQ", 833: "mM", 944: "W"}.items() for c in cs}


def largo(texto: str, cuerpo: float) -> float:
    return sum(ANCHO.get(c, 556) for c in texto) * cuerpo / 1000


def dibuja(paginas: list[list[tuple]], cuerpo: float = 8, letras: bool = False, girada: bool = False, seguido: bool = False, clave: bool = False) -> bytes:
    """Un PDF en Helvetica. Cada cosa es (x, y desde arriba, texto); con «>» delante del texto, `x` es donde acaba. `letras`: cada letra por
    su lado. `girada`: página apaisada que se escribe de lado. `seguido`: toda la página en un solo bloque, con saltos relativos."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    hojas = []
    for cosas in paginas:
        ops, x_a, y_a = [f"BT /F1 {cuerpo} Tf"] if seguido else [], 0.0, 0.0
        for x, y, texto in cosas:
            if texto.startswith(">"):
                texto = texto[1:]
                x -= largo(texto, cuerpo)
            trozos = [(x, texto)]
            if letras:
                trozos, a = [], x
                for c in texto:
                    if c != " ":
                        trozos.append((a, c))
                    a += largo(c, cuerpo) + 0.3
            for a, t in trozos:
                t = re.sub(r"([\\()])", r"\\\1", t)
                if seguido:
                    ops.append(f"{a - x_a:.2f} {-(y - y_a):.2f} Td ({t}) Tj")
                    x_a, y_a = a, y
                elif girada:
                    ops.append(f"BT /F1 {cuerpo} Tf 0 1 -1 0 {y:.2f} {a:.2f} Tm ({t}) Tj ET")
                else:
                    ops.append(f"BT /F1 {cuerpo} Tf 1 0 0 1 {a:.2f} {800 - y:.2f} Tm ({t}) Tj ET")
        s = "\n".join([*ops, "ET"] if seguido else ops).encode("cp1252")
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(s), s))
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] %s /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>"
                    % (b"/Rotate 90" if girada else b"", len(objs)))
        hojas.append(len(objs))
    objs[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(hojas), b" ".join(b"%d 0 R" % h for h in hojas))
    out, xref = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, start=1):
        xref.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    fin = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % x for x in xref)
    cifrado = (b"/Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <%s> /U <%s> >> /ID [<00> <00>]" % (b"11" * 32, b"22" * 32)) if clave else b""
    return out + b"trailer << /Size %d /Root 1 0 R %s >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, cifrado, fin)


def tabla(y: float, xs: list, filas: list[list[str]], paso: float = 14) -> list[tuple]:
    """Filas de celdas a partir de `y`. En `xs`, dónde empieza cada columna o, si es negativo, dónde acaba."""
    return [(abs(x), y + i * paso, (">" if x < 0 else "") + c) for i, f in enumerate(filas) for x, c in zip(xs, f, strict=False) if c]


XS = [40, 100, -400, -470, -550]  # fecha, concepto y tres columnas de importes por la derecha

ESPANOL = [[(40, 40, "Banco Inventado, S.A."), (40, 60, "IBAN ES82 0000 0000 0000 0000 0000"), (300, 60, "Periodo del 01/12/2025 al 31/01/2026"),
            *tabla(100, [40, 100, -470, -550], [["Fecha", "Concepto", "Importe", "Saldo"], ["", "SALDO ANTERIOR", "", "1.000,00"],
                                              ["30/12", "Compra en Panadería Falsa", "-4,20", "995,80"], ["31/12", "Nómina de Empresa Ficticia", "1.500,00", "2.495,80"],
                                              ["02/01", "Recibo Luz Imaginaria", "-60,00", "2.435,80"], ["", "SALDO FINAL", "", "2.435,80"]]),
            (40, 700, "Este documento no sirve como justificante. Consulte las condiciones y comisiones del 1,50 en su oficina.")]]

INGLES = [[(40, 40, "Made Up Bank plc"), (40, 60, "Statement period 3 January 2026 to 2 February 2026"),
           (40, 80, "Opening balance"), (200, 80, "£500.00"), (40, 92, "Closing balance"), (200, 92, "£1,430.50"),
           *tabla(130, XS, [["Date", "Description", "Money out", "Money in", "Balance"], ["03 Jan", "CARD PAYMENT TO", "", "", ""], ["", "PRETEND GROCER LEEDS", "12.50", "", "487.50"],
                            ["", "DIRECT DEBIT", "", "", ""], ["", "FAKE ENERGY LTD", "45.00", "", ""], ["", "BANK GIRO CREDIT", "", "", ""], ["", "INVENTED SALARY", "", "1,000.00", "1,442.50"],
                            ["02 Feb", "CARD PAYMENT TO", "", "", ""], ["", "NOWHERE CAFE", "12.00", "", "1,430.50"]]),
           (40, 400, "Total"), *tabla(400, XS, [["", "", "69.50", "1,000.00"]])]]

ALEMAN = [[(40, 40, "Erfundene Bank AG"), (40, 60, "Kontoauszug 28.02.2026"), (40, 72, "IBAN DE36 0000 0000 0000 0000 00"),
           *tabla(100, [40, 95, 150, -550], [["Buchungstag", "Wertstellung", "Verwendungszweck", "Betrag in EUR"]]),
           *tabla(114, [40, 95, 150, -550], [["24.02.", "24.02.", "Gehalt Musterfirma GmbH", "2.300,00 H"], ["", "", "Lohn 02/26", ""], ["25.02.", "25.02.", "Miete März", "900,00 S"],
                                            ["", "", "Klara Beispiel", ""], ["27.02.", "28.02.", "Kartenzahlung Supermarkt Erfunden", "65,50 S"]]),
           (150, 200, "Alter Kontostand"), *tabla(200, [-550], [["100,00 H"]]), (150, 214, "Neuer Kontostand"), *tabla(214, [-550], [["1.434,50 H"]])]]

FRANCES = [[(40, 40, "Banque Imaginaire"), (40, 60, "Relevé de compte du 01/01/2026 au 31/01/2026"),
            *tabla(100, [40, 85, 130, -450, -540], [["Date", "Valeur", "Libellé", "Débit", "Crédit"], ["", "", "SOLDE CREDITEUR AU 31/12/2025", "", "1 200,00"],
                                                   ["02.01", "02.01", "CARTE BOULANGERIE FICTIVE", "4,20", ""], ["05.01", "05.01", "VIR SEPA RECU SOCIETE FICTIVE", "", "1 850,00"],
                                                   ["", "", "SALAIRE JANVIER", "", ""], ["29.01", "31.01", "PRLV SEPA ELECTRICITE INVENTEE", "60,10", ""],
                                                   ["", "", "TOTAL DES MOUVEMENTS", "64,30", "1 850,00"], ["", "", "SOLDE CREDITEUR AU 31/01/2026", "", "2 985,70"]])]]

AMERICANO = [[(40, 40, "Fictional National Bank"), (40, 60, "December 20, 2025 through January 21, 2026"), (40, 90, "Beginning Balance"), (200, 90, "$1,000.00"),
              (40, 102, "Ending Balance"), (200, 102, "$2,410.25"), (40, 130, "DEPOSITS AND ADDITIONS"),
              *tabla(146, [40, 100, -550], [["DATE", "DESCRIPTION", "AMOUNT"], ["12/26", "Payroll Made Up Inc", "$1,500.00"], ["01/05", "Online Transfer From Nobody", "25.25"],
                                          ["Total Deposits and Additions", "", "$1,525.25"]]), (40, 220, "WITHDRAWALS"),
              *tabla(236, [40, 100, -550], [["DATE", "DESCRIPTION", "AMOUNT"], ["12/28", "Pretend Coffee Seattle WA", "$15.00"], ["01/10", "Imaginary Power Co", "100.00"]]),
              (40, 500, "In case of errors, write to us within 60 days after the date of the statement.")]]

DOS_LINEAS = [[(40, 40, "Conta 00001234567"), *tabla(80, [40, 95, 150, -470, -550], [["Data", "Data", "Descrição", "Montante", "Saldo"], ["mov.", "valor", "do movimento", "EUR", "contabilístico"]], 9),
               *tabla(110, [40, 95, 150, -470, -550], [["2026-01-02", "2026-01-02", "COMPRA PADARIA INVENTADA", "-3,10", "96,90"], ["2026-01-03", "2026-01-04", "TRF DE NINGUEM", "50,00", "146,90"],
                                                    ["2026-01-07", "2026-01-07", "PAG LUZ FICTICIA", "-46,90", "100,00"]])]]

VARIAS_PAGINAS = [[*tabla(60, [40, 100, -470, -550], [["Data operazione", "Descrizione", "Importo", "Saldo"]]),
                   *tabla(74, [40, 100, -470, -550], [["01/03/2026", "Pagamento Bar Inventato", "-2,50", "997,50"], ["02/03/2026", "Bonifico Ditta Falsa", "300,00", "1.297,50"]]),
                   (40, 780, "Banca Immaginaria S.p.A. - capitale sociale interamente versato"), (500, 780, "Pagina 1 di 3")],
                  [*tabla(60, [40, 100, -470, -550], [["Data operazione", "Descrizione", "Importo", "Saldo"]]),
                   *tabla(74, [40, 100, -470, -550], [["05/03/2026", "Addebito Gas Finto", "-97,50", "1.200,00"], ["", "Mandato 000", "", ""]]),
                   (40, 780, "Banca Immaginaria S.p.A. - capitale sociale interamente versato"), (500, 780, "Pagina 2 di 3")],
                  [*tabla(74, [40, 100, -470, -550], [["09/03/2026", "Prelievo Bancomat", "-200,00", "1.000,00"]]),
                   (40, 780, "Banca Immaginaria S.p.A. - capitale sociale interamente versato"), (500, 780, "Pagina 3 di 3")]]

SIN_TITULOS = [[(40, 40, "Listado de operaciones"), *tabla(80, [40, 110, -470, -550], [["13/02/2026", "Alquiler piso inventado", "-700,00", "300,00"],
                                                                               ["14/02/2026", "Transferencia de nadie", "50,00", "350,00"], ["20/02/2026", "Farmacia Falsa", "-9,95", "340,05"]])]]

TARJETA = [[(40, 40, "Statement date 15 March 2026"), (40, 60, "Previous balance"), (200, 60, "250.00"), (40, 72, "New balance"), (200, 72, "91.49"),
            *tabla(100, [40, 90, 150, -550], [["Trans", "Posting", "Description", "Amount"], ["date", "date", "", "(GBP)"]], 9),
            *tabla(130, [40, 90, 150, -550], [["20 Feb", "21 Feb", "INVENTED BOOKS LONDON", "20.00"], ["01 Mar", "02 Mar", "PAYMENT RECEIVED THANK YOU", "250.00 CR"],
                                            ["05 Mar", "06 Mar", "MADE UP RAIL", "71.49"]])]]

PARENTESIS = [[(40, 40, "Saldo inicial"), (160, 40, "0,00"), (40, 52, "Saldo final"), (160, 52, "85,00"),
               *tabla(80, [40, 100, -550], [["Fecha", "Detalle", "Monto"], ["03/02/2026", "Pago tienda inventada", "(15,00)"], ["15/02/2026", "Ingreso inventado", "100,00"]])]]

SIGNO_DETRAS = [[*tabla(80, [40, 100, -470, -550], [["Datum", "Omschrijving", "Bedrag", "Saldo"], ["14-01-2026", "Betaling Verzonnen Winkel", "12,00-", "88,00+"],
                                                   ["15-01-2026", "Overboeking Niemand", "30,00+", "118,00+"], ["16-01-2026", "Incasso Nepstroom", "18,00-", "100,00+"]])]]

NUEVO_ARRIBA = [[*tabla(80, [40, 110, -550], [["Fecha", "Descripción", "Importe"]]), (430, 80, "Balance"),
                 *tabla(94, [40, 110, -550, -480], [["16/01/2026", "Tercero inventado", "-10,00", "80,00"], ["15/01/2026", "Segundo inventado", "-5,00", "90,00"],
                                                  ["14/01/2026", "Primero inventado", "95,00", "95,00"]])]]

TITULOS_A_LA_IZQUIERDA = [[(40, 60, "Date"), (100, 60, "Details"), (300, 60, "Debit"), (380, 60, "Credit"), (460, 60, "Balance"),
                           *tabla(74, [40, 100, -370, -450, -550], [["Jan 3, 2026", "Shop of Nothing", "10.00", "", "90.00"], ["Jan 9, 2026", "Refund of Nothing", "", "4.00", "94.00"],
                                                                 ["Jan 14, 2026", "Rent of Nothing", "94.00", "", "0.00"]])]]

SIN_CENTIMOS = [[*tabla(80, [40, 110, -400, -470, -550], [["Fecha", "Descripción", "Cargos", "Abonos", "Saldo"], ["05/01/2026", "Compra almacén ficticio", "12.500", "", "487.500"],
                                                         ["20/01/2026", "Abono sueldo inventado", "", "900.000", "1.387.500"], ["28/01/2026", "Pago luz falsa", "38.000", "", "1.349.500"]])]]

# lo que sale: (páginas, cómo se dibuja, [(fecha, importe, concepto)])
CASOS = {
    "español, sin año y con salto de diciembre a enero": (ESPANOL, {}, [
        ("2025-12-30", -4.2, "Compra en Panadería Falsa"), ("2025-12-31", 1500, "Nómina de Empresa Ficticia"), ("2026-01-02", -60, "Recibo Luz Imaginaria")]),
    "inglés, la fecha solo en el primero del día y el importe en la última línea": (INGLES, {}, [
        ("2026-01-03", -12.5, "CARD PAYMENT TO PRETEND GROCER LEEDS"), ("2026-01-03", -45, "DIRECT DEBIT FAKE ENERGY LTD"),
        ("2026-01-03", 1000, "BANK GIRO CREDIT INVENTED SALARY"), ("2026-02-02", -12, "CARD PAYMENT TO NOWHERE CAFE")]),
    "alemán, Soll y Haben, concepto debajo y saldos al pie": (ALEMAN, {}, [
        ("2026-02-24", 2300, "Gehalt Musterfirma GmbH Lohn 02/26"), ("2026-02-25", -900, "Miete März Klara Beispiel"), ("2026-02-27", -65.5, "Kartenzahlung Supermarkt Erfunden")]),
    "francés, dos columnas, miles con espacio y saldos solo al principio y al final": (FRANCES, {}, [
        ("2026-01-02", -4.2, "CARTE BOULANGERIE FICTIVE"), ("2026-01-05", 1850, "VIR SEPA RECU SOCIETE FICTIVE SALAIRE JANVIER"),
        ("2026-01-29", -60.1, "PRLV SEPA ELECTRICITE INVENTEE")]),
    "estadounidense, ingresos y gastos en dos tablas iguales y sin signo": (AMERICANO, {}, [
        ("2025-12-26", 1500, "Payroll Made Up Inc"), ("2026-01-05", 25.25, "Online Transfer From Nobody"),
        ("2025-12-28", -15, "Pretend Coffee Seattle WA"), ("2026-01-10", -100, "Imaginary Power Co")]),
    "portugués, cabecera en dos líneas": (DOS_LINEAS, {}, [
        ("2026-01-02", -3.1, "COMPRA PADARIA INVENTADA"), ("2026-01-03", 50, "TRF DE NINGUEM"), ("2026-01-07", -46.9, "PAG LUZ FICTICIA")]),
    "italiano, tres páginas con pie y la última sin cabecera": (VARIAS_PAGINAS, {}, [
        ("2026-03-01", -2.5, "Pagamento Bar Inventato"), ("2026-03-02", 300, "Bonifico Ditta Falsa"), ("2026-03-05", -97.5, "Addebito Gas Finto Mandato 000"),
        ("2026-03-09", -200, "Prelievo Bancomat")]),
    "sin títulos de columna": (SIN_TITULOS, {}, [
        ("2026-02-13", -700, "Alquiler piso inventado"), ("2026-02-14", 50, "Transferencia de nadie"), ("2026-02-20", -9.95, "Farmacia Falsa")]),
    "tarjeta, CR en los pagos y lo que se debe": (TARJETA, {}, [
        ("2026-02-20", -20, "INVENTED BOOKS LONDON"), ("2026-03-01", 250, "PAYMENT RECEIVED THANK YOU"), ("2026-03-05", -71.49, "MADE UP RAIL")]),
    "gastos entre paréntesis": (PARENTESIS, {}, [("2026-02-03", -15, "Pago tienda inventada"), ("2026-02-15", 100, "Ingreso inventado")]),
    "neerlandés, el signo detrás": (SIGNO_DETRAS, {}, [
        ("2026-01-14", -12, "Betaling Verzonnen Winkel"), ("2026-01-15", 30, "Overboeking Niemand"), ("2026-01-16", -18, "Incasso Nepstroom")]),
    "lo nuevo arriba y el saldo antes que el importe": (NUEVO_ARRIBA, {}, [
        ("2026-01-16", -10, "Tercero inventado"), ("2026-01-15", -5, "Segundo inventado"), ("2026-01-14", 95, "Primero inventado")]),
    "títulos a la izquierda e importes a la derecha, el mes delante": (TITULOS_A_LA_IZQUIERDA, {}, [
        ("2026-01-03", -10, "Shop of Nothing"), ("2026-01-09", 4, "Refund of Nothing"), ("2026-01-14", -94, "Rent of Nothing")]),
    "chileno, sin céntimos": (SIN_CENTIMOS, {}, [
        ("2026-01-05", -12500, "Compra almacén ficticio"), ("2026-01-20", 900000, "Abono sueldo inventado"), ("2026-01-28", -38000, "Pago luz falsa")]),
}
# deducido de los números: los ingresos, los gastos y los cheques van en tablas aparte sin signo, y hay otra de saldos diarios que no es de movimientos
CHEQUES = [[(40, 40, "Statement period 05/01/2026 - 05/31/2026"), (40, 60, "Beginning balance"), (200, 60, "$2,000.00"), (40, 72, "Ending balance"), (200, 72, "$2,250.00"),
            (40, 100, "Deposits"), *tabla(114, [40, 130, -550], [["DATE", "DESCRIPTION", "AMOUNT"], ["05/01", "PAYROLL MADE UP INC", "$700.00"]]),
            (40, 160, "Withdrawals"), *tabla(174, [40, 130, -550], [["DATE", "DESCRIPTION", "AMOUNT"], ["05/04", "PRETEND MARKET", "$84.17"], ["05/09", "NOWHERE ATM", "$165.83"]]),
            (40, 230, "Checks paid"), *tabla(244, [40, 130, -550], [["CHECK NO.", "DATE", "AMOUNT"], ["1021", "05/05", "$200.00"]]),
            (40, 290, "Daily ending balance"), *tabla(304, [40, -250, 330, -550], [["DATE", "BALANCE", "DATE", "BALANCE"], ["05/01", "$2,700.00", "05/05", "$2,415.83"], ["05/04", "$2,615.83", "05/09", "$2,250.00"]])]]

# la fecha va sin título: qué columna es el cargo y cuál el abono lo dice el saldo
SIN_TITULO_DE_FECHA = [[*tabla(80, XS, [["Détails", "", "Chèques et débits", "Dépôts et crédits", "Solde"], ["02 janv. 26", "MARCHE FICTIF", "51,30 $", "", "1 598,70 $"],
                                       ["05 janv. 26", "PAIE INVENTEE", "", "610,33 $", "2 209,03 $"], ["06 janv. 26", "CAFE IMAGINAIRE", "0,45 $", "", "2 208,58 $"]])]]

INDIO = [[*tabla(80, XS, [["Date", "Particulars", "Withdrawal", "Deposit", "Balance"], ["01-02-2026", "UPI PRETEND GROCER", "1,126.40", "", "1,30,715.70"],
                         ["03-02-2026", "SALARY MADE UP LTD", "", "92,000.00", "2,22,715.70"], ["09-02-2026", "RENT NOBODY", "12,715.70", "", "2,10,000.00"]])]]

SIN_SIGNO_CON_SALDO = [[(40, 60, "Opening balance"), (200, 60, "100.00"),
                        *tabla(80, [40, 110, -470, -550], [["Date", "Description", "Amount", "Balance"], ["03/01/2026", "Shop of Nothing", "10.00", "90.00"],
                                                         ["19/01/2026", "Salary of Nothing", "40.00", "130.00"], ["20/01/2026", "Rent of Nothing", "30.00", "100.00"]])]]

# el año en la línea de debajo de la fecha, el IBAN de la otra parte en el concepto y el propio en cada página
_CABEZA = [(40, 60, "Auszug"), (200, 60, "IBAN"), (40, 72, "7"), (200, 72, "DE36 0000 0000 0000 0000 00")]
_TITULOS = ["Buchung", "Valuta", "Vorgang", "Soll", "Haben"]
IBAN_AJENO = [[*_CABEZA, (400, 60, "Alter Saldo"), (400, 72, "EUR"), (550, 72, ">+ 500,00"),
               *tabla(100, [40, 90, 140, -470, -550], [_TITULOS, ["23.05.", "20.05.", "SEPA Gutschrift Niemand", "", "+ 100,00"], ["2026", "2026", "IBAN ES82 0000 0000 0000 0000 0000", "", ""],
                                                     ["24.05.", "24.05.", "Miete Beispiel", "- 400,00", ""], ["2026", "2026", "IBAN FR12 0000 0000 0000 0000 0000 000", "", ""]], 12)],
              [*_CABEZA, *tabla(100, [40, 90, 140, -470, -550], [_TITULOS, ["26.05.", "26.05.", "Strom Erfunden", "- 50,00", ""], ["2026", "2026", "Kunde 00", "", ""]], 12),
               (40, 160, "Kontonummer"), (400, 160, "Neuer Saldo"), (400, 176, "EUR"), (550, 176, ">+ 150,00")]]

TITULOS_PARTIDOS = [[(40, 40, "Statement period 11/01/2026 - 11/30/2026"),
                     (400, 80, ">Deposits/"), (470, 80, ">Withdrawals/"), (550, 80, ">Ending daily"), (40, 90, "Date"), (100, 90, "Description"), (400, 90, ">Additions"),
                     (470, 90, ">Subtractions"), (550, 90, ">balance"),
                     *tabla(104, XS, [["11/2", "Shop of Nothing", "", "10.00", "90.00"], ["11/9", "Salary of Nothing", "40.00", "", "130.00"], ["11/12", "Rent of Nothing", "", "30.00", "100.00"]]),
                     (40, 160, "Totals"), *tabla(160, XS, [["", "", "$40.00", "$40.00"]])]]

SOLO_EL_SALDO_CON_CENTIMOS = [[(40, 40, "Statement period 1 November 2026 to 30 November 2026"),
                               *tabla(80, XS, [["Date", "Description", "Debit", "Credit", "Balance"], ["Nov - 01", "Rent of Nothing", "5,000", "", "95,000.00"],
                                              ["Nov – 03", "Bank fee", "30", "", "94,970.00"], ["Nov – 09", "Sale of Nothing", "", "450", "95,420.00"]])]]

SIN_NINGUN_CENTIMO = [[*tabla(80, XS, [["Date", "Description", "Withdrawals", "Deposits", "Balance"], ["01/05/2026", "Balance Forward", "", "", "$5,000"],
                                      ["13/05/2026", "ATM of Nothing", "$1,103", "", "$3,897"], ["15/05/2026", "Employer of Nothing", "", "$1,500", "$5,397"]]),
                       *tabla(150, XS, [["", "", "$1,103", "$1,500"]])]]

CASOS |= {
    "alemán, el IBAN de la otra parte en el concepto y el año debajo de la fecha": (IBAN_AJENO, {}, [
        ("2026-05-23", 100, "SEPA Gutschrift Niemand IBAN ES82 0000 0000 0000 0000 0000"), ("2026-05-24", -400, "Miete Beispiel IBAN FR12 0000 0000 0000 0000 0000 000"),
        ("2026-05-26", -50, "Strom Erfunden Kunde 00")]),
    "estadounidense, títulos en dos líneas con dos nombres": (TITULOS_PARTIDOS, {}, [
        ("2026-11-02", -10, "Shop of Nothing"), ("2026-11-09", 40, "Salary of Nothing"), ("2026-11-12", -30, "Rent of Nothing")]),
    "céntimos solo en el saldo, y un guion entre el mes y el día": (SOLO_EL_SALDO_CON_CENTIMOS, {}, [
        ("2026-11-01", -5000, "Rent of Nothing"), ("2026-11-03", -30, "Bank fee"), ("2026-11-09", 450, "Sale of Nothing")]),
    "ningún céntimo, y los totales sin decir que lo son": (SIN_NINGUN_CENTIMO, {}, [
        ("2026-05-13", -1103, "ATM of Nothing"), ("2026-05-15", 1500, "Employer of Nothing")]),
    "ingresos, gastos y cheques aparte, y una tabla de saldos diarios": (CHEQUES, {}, [
        ("2026-05-01", 700, "PAYROLL MADE UP INC"), ("2026-05-04", -84.17, "PRETEND MARKET"), ("2026-05-09", -165.83, "NOWHERE ATM"), ("2026-05-05", -200, "1021")]),
    "canadiense, sin título en la fecha": (SIN_TITULO_DE_FECHA, {}, [
        ("2026-01-02", -51.3, "MARCHE FICTIF"), ("2026-01-05", 610.33, "PAIE INVENTEE"), ("2026-01-06", -0.45, "CAFE IMAGINAIRE")]),
    "indio, los miles de dos en dos": (INDIO, {}, [
        ("2026-02-01", -1126.4, "UPI PRETEND GROCER"), ("2026-02-03", 92000, "SALARY MADE UP LTD"), ("2026-02-09", -12715.7, "RENT NOBODY")]),
    "importes sin signo y el saldo al lado": (SIN_SIGNO_CON_SALDO, {}, [
        ("2026-01-03", -10, "Shop of Nothing"), ("2026-01-19", 40, "Salary of Nothing"), ("2026-01-20", -30, "Rent of Nothing")]),
    "letra a letra": (INGLES, {"letras": True}, CASOS["inglés, la fecha solo en el primero del día y el importe en la última línea"][2]),
    "página girada": (ESPANOL, {"girada": True}, CASOS["español, sin año y con salto de diciembre a enero"][2]),
    "todo en un bloque": (FRANCES, {"seguido": True}, CASOS["francés, dos columnas, miles con espacio y saldos solo al principio y al final"][2]),
}


def _lee(content: bytes):
    filas = lee_tabla(content)[1]
    p, dudas = perfiles.propone(filas)
    r = perfiles.aplica(filas, p, "prueba")
    return p, dudas, r, perfiles.comprueba_pdf(r)


@pytest.mark.parametrize("caso", CASOS)
def test_se_lee_entero_y_sus_saldos_lo_comprueban(caso):
    paginas, como, espera = CASOS[caso]
    _p, _dudas, r, c = _lee(dibuja(paginas, **como))
    assert [(m["date"], m["amount"], m["escrito"]) for m in r.movs] == espera
    assert c["seguro"] and not r.incompletas and not r.fuera


def _cambia(paginas, viejo: str, nuevo: str | None):
    """Las mismas páginas con un texto cambiado o, con None, sin él."""
    assert any(viejo in t for p in paginas for *_xy, t in p)
    return [[(x, y, t.replace(viejo, nuevo or "")) for x, y, t in p if nuevo is not None or viejo not in t] for p in paginas]


@pytest.mark.parametrize("paginas,viejo,nuevo", [
    (ESPANOL, "-60,00", "-61,00"), (INGLES, "45.00", "54.00"), (FRANCES, "1 850,00", "1 580,00"), (ALEMAN, "65,50 S", "65,50 H"),
    (DOS_LINEAS, "146,90", "146,09"), (PARENTESIS, "(15,00)", "15,00"), (VARIAS_PAGINAS, "-97,50", "-97,05"), (SIGNO_DETRAS, "30,00+", "30,00-"),
])
def test_si_los_saldos_no_cuadran_no_se_da_por_bueno(paginas, viejo, nuevo):
    *_x, c = _lee(dibuja(_cambia(paginas, viejo, nuevo)))
    assert c["descuadres"] and not c["seguro"]


def test_sin_saldos_se_lee_pero_no_se_da_por_comprobado():
    paginas = [[*tabla(80, [40, 110, -550], [["Date", "Description", "Amount"], ["03/01/2026", "Shop of Nothing", "-10.00"], ["19/01/2026", "Salary of Nothing", "40.00"]])]]
    _p, _d, r, c = _lee(dibuja(paginas))
    assert [m["amount"] for m in r.movs] == [-10, 40] and not c["seguro"] and c["con_saldo"] == 0


def test_lo_que_va_detras_del_ultimo_saldo_no_esta_comprobado():
    paginas = _cambia(_cambia(ESPANOL, "2.435,80", None), "SALDO FINAL", None)
    *_x, c = _lee(dibuja(paginas))
    assert c["sin_comprobar"] == 1 and not c["descuadres"] and not c["seguro"]


def test_una_linea_con_fecha_y_un_importe_que_no_se_entiende_se_ve():
    _p, _d, r, _c = _lee(dibuja(_cambia(VARIAS_PAGINAS, "300,00", "3OO,00")))
    assert r.incompletas == 1 and len(r.movs) == 3


def test_lo_que_va_detras_del_saldo_final_no_es_un_movimiento():
    pie = [(100, 184, "Comisiones del periodo"), (470, 184, ">12,00"), (40, 198, "Compruebe la fecha y el importe de cada movimiento de su extracto.")]
    _p, _d, r, c = _lee(dibuja([ESPANOL[0] + pie]))
    assert len(r.movs) == 3 and r.incompletas == 1 and not c["descuadres"]


@pytest.mark.parametrize("periodo", ["Extracto de enero de 2026", "Fecha de emisión: 03/01/2026", "Del 28 de diciembre de 2025 al 5 de enero de 2026"])
def test_el_anio_sale_de_lo_que_ponga_encima_de_la_tabla(periodo):
    _p, _d, r, c = _lee(dibuja(_cambia(ESPANOL, "Periodo del 01/12/2025 al 31/01/2026", periodo)))
    assert [m["date"] for m in r.movs] == ["2025-12-30", "2025-12-31", "2026-01-02"] and c["seguro"]


def test_un_saldo_deudor_sin_signo_y_el_concepto_sin_titulo():
    paginas = _cambia(_cambia(_cambia(FRANCES, "Libellé", None), "SOLDE CREDITEUR AU 31/12/2025", "SOLDE DEBITEUR AU 31/12/2025"), "2 985,70", "585,70")
    _p, _d, r, c = _lee(dibuja(paginas))
    assert [m["amount"] for m in r.movs] == [-4.2, 1850, -60.1] and c["seguro"]


def _solo(filas: list[list[tuple]]) -> tuple[list[tuple], bool]:
    _p, _d, leido, prueba = _lee(dibuja([[(40, 40, "Banco Inventado"), *((x, 80 + 14 * i, t) for i, f in enumerate(filas) for x, t in f)]]))
    return [(m["date"], m["amount"], m["balance"], m["escrito"]) for m in leido.movs], prueba["seguro"]


def test_el_saldo_y_la_fecha_valor_escritos_bajo_cada_movimiento_no_son_movimientos():
    fichas = [("12 nov 2026", "Pan Falso", "-4,20", "Saldo: 995,80"), ("10 nov 2026", "Bizum Nadie", "50,00", "Saldo: 1.000,00"), ("09 nov 2026", "Luz Imaginaria", "-60,00", "Saldo: 950,00")]
    movs, seguro = _solo([f for d, c, i, s in fichas for f in ([(40, d), (110, c), (550, f">{i}")], [(110, "Mandato XY12"), (550, f">{s}")], [(110, f"Fecha valor: {d}")])])
    assert movs == [("2026-11-12", -4.2, 995.8, "Pan Falso Mandato XY12"), ("2026-11-10", 50.0, 1000.0, "Bizum Nadie Mandato XY12"),
                    ("2026-11-09", -60.0, 950.0, "Luz Imaginaria Mandato XY12")]
    assert seguro


def test_la_fecha_puede_ser_el_titulo_de_los_movimientos_de_ese_dia():
    movs, seguro = _solo([[(40, "Sábado, 28 de noviembre de 2026")], [(40, "Pan Falso"), (550, ">-4,20")], [(40, "Tarjeta 1234")], [(40, "Compra 12/03 Cine"), (550, ">-9,00")],
                          [(40, "Miércoles, 25 de noviembre de 2026")], [(40, "Bizum 11/03 Nadie"), (550, ">1.500,00")]])
    assert movs == [("2026-11-28", -4.2, None, "Pan Falso Tarjeta 1234"), ("2026-11-28", -9.0, None, "Compra 12/03 Cine"), ("2026-11-25", 1500.0, None, "Bizum 11/03 Nadie")]
    assert not seguro


def test_la_fecha_puede_ir_en_la_linea_de_debajo():
    movs, seguro = _solo([[(40, "Description"), (430, "Incoming"), (490, "Outgoing"), (530, "Amount")],
                          [(40, "Paid Nowhere Cafe"), (510, ">-5.00"), (560, ">1,095.00")], [(40, "15 August 2026 - Card")],
                          [(40, "Invented Salary"), (460, ">1,000.00"), (560, ">1,100.00")], [(40, "14 August 2026 - Transfer")],
                          [(40, "Fake Energy"), (510, ">-20.00"), (560, ">100.00")], [(40, "3 August 2026 - Transfer")]])
    assert [m[:3] for m in movs] == [("2026-08-15", -5.0, 1095.0), ("2026-08-14", 1000.0, 1100.0), ("2026-08-03", -20.0, 100.0)]
    assert seguro


def test_la_segunda_fecha_no_entra_en_el_concepto_aunque_no_se_conozca_su_titulo():
    movs, seguro = _solo([[(40, "Zut"), (100, "Zat"), (380, "Zit"), (470, "Zot"), (530, "Saldo")], [(40, "02/07/2026"), (100, "Pan Falso"), (380, "04/07/2026"), (500, ">-5,00"), (560, ">95,00")],
                          [(40, "03/07/2026"), (100, "Cine Nada"), (380, "03/07/2026"), (500, ">-10,00"), (560, ">85,00")], [(40, "05/07/2026"), (100, "Bizum"), (380, "05/07/2026"), (500, ">15,00"), (560, ">100,00")]])
    assert movs == [("2026-07-02", -5.0, 95.0, "Pan Falso"), ("2026-07-03", -10.0, 85.0, "Cine Nada"), ("2026-07-05", 15.0, 100.0, "Bizum")]
    assert seguro


def test_en_una_tarjeta_vale_la_fecha_de_la_compra_y_no_la_de_apunte():
    movs, _seguro = _solo([[(40, "Date of transaction"), (160, "Date posted"), (240, "Description"), (550, ">Amount")],
                           [(40, "18 Oct 2026"), (160, "20 Oct 2026"), (240, "Fake Shop"), (550, ">-5.00")], [(40, "19 Oct 2026"), (160, "19 Oct 2026"), (240, "No Cafe"), (550, ">-6.00")]])
    assert [m[0] for m in movs] == ["2026-10-18", "2026-10-19"]


def test_un_titulo_con_barra_es_una_sola_columna_y_el_ancho_puede_cambiar_de_pagina():
    def hoja(x: float, d: str) -> list[tuple]:
        titulo = [(40, 80, "Fecha"), (x, 80, "Establecimiento / Concepto"), (x + 280, 80, "Referencia"), (550, 80, ">Importe")]
        return [*titulo, *((a, 94 + 14 * i, t) for i in range(3) for a, t in ((40, f"0{i + 1}/{d}/2026"), (x, "Pago con tarjeta Pan Falso"), (x + 280, "7294919105"), (550, f">-{i + 1},00")))]
    _p, _d, leido, _prueba = _lee(dibuja([hoja(110, "03"), hoja(95, "04")]))
    assert [m["escrito"] for m in leido.movs] == ["Pago con tarjeta Pan Falso"] * 6


def _cuatro(filas: list[list[str]], *encima: str, xs: tuple = (40, 110, -470, -550)):
    """Una tabla de Date, Description, Amount y Balance."""
    paginas = [[*((40, 40 + 12 * i, t) for i, t in enumerate(("Made Up Bank", *encima))), *tabla(100, list(xs), filas)]]
    return _lee(dibuja(paginas))


DDAB = ["Date", "Description", "Amount", "Balance"]


def test_si_falta_un_trozo_que_cuadra_por_su_cuenta_se_ve():
    filas = [DDAB, ["13/03/2026", "Pan Falso", "-5.00", "495.00"], ["14/03/2026", "Cafe", "-5.00", "490.00"], ["20/03/2026", "Cargo", "-10.00", "990.00"], ["21/03/2026", "Devolucion", "10.00", "1,000.00"]]
    *_x, prueba = _cuatro(filas)
    assert prueba["descuadres"] and not prueba["seguro"]
    # el mismo dinero yendo y viniendo, pero enganchado al resto, sí vale
    *_x, prueba = _cuatro([DDAB, ["13/03/2026", "A", "-5.00", "495.00"], ["14/03/2026", "B", "5.00", "500.00"], ["20/03/2026", "C", "-5.00", "495.00"], ["21/03/2026", "D", "-10.00", "485.00"]])
    assert prueba["seguro"]


def test_una_tarjeta_con_lo_que_se_debe_en_cada_fila():
    filas = [DDAB, ["20 Feb 2026", "INVENTED BOOKS", "20.00", "270.00"], ["01 Mar 2026", "PAYMENT THANK YOU", "-250.00", "20.00"], ["05 Mar 2026", "MADE UP RAIL", "71.49", "91.49"]]
    p, _d, leido, prueba = _cuatro(filas, "Minimum payment due 25.00")
    assert p.tarjeta and [m["amount"] for m in leido.movs] == [-20.0, 250.0, -71.49] and prueba["seguro"]
    p, _d, leido, prueba = _cuatro(filas, "Credit card")  # solo lo parece: que lo diga una persona
    assert not p.tarjeta and prueba["al_reves"] and not prueba["seguro"]


DEBAJO = [[(40, "Description"), (430, "Incoming"), (490, "Outgoing"), (530, "Amount")], [(40, "Paid Nowhere"), (510, ">-5.00"), (560, ">1,095.00")], [(40, "15 August 2026 - Card")],
          [(40, "Invented Salary"), (460, ">1,000.00"), (560, ">1,100.00")], [(40, "Ref 12345")], [(40, "14 August 2026 - Transfer")], [(40, "Fake Energy"), (510, ">-20.00"), (560, ">100.00")],
          [(40, "10 August 2026 - Card")], [(40, "Grocer"), (510, ">-10.00"), (560, ">120.00")], [(40, "9 August 2026 - Card")], [(40, "Shop"), (510, ">-15.00"), (560, ">130.00")], [(40, "8 August 2026 - Card")]]


def test_nadie_toma_la_fecha_del_movimiento_de_al_lado():
    movs, _seguro = _solo(DEBAJO)
    assert [m[0] for m in movs] == ["2026-08-15", "2026-08-14", "2026-08-10", "2026-08-09", "2026-08-08"]
    _movs, seguro = _solo([f for i, f in enumerate(DEBAJO) if i != 5])  # al segundo le falta la suya
    assert not seguro
    _movs, seguro = _solo([*DEBAJO[:2], *([(40, t)] for t in ("Card 1234", "London", "Ref 99")), *DEBAJO[2:]])  # y aquí el primero la tiene demasiado lejos
    assert not seguro
    movs, _seguro = _solo([*DEBAJO, [(40, "Overdraft limit £500.00")]])
    assert len(movs) == 5
    movs, _seguro = _solo([[(40, "Lunes, 30 de noviembre de 2026")], [(40, "Pan Falso"), (550, ">-4,20")], [(40, "Viernes, 27 de noviembre de 2026 (2 mov.)")], [(40, "Cine"), (550, ">-9,00")],
                           [(40, "Miércoles, 25 de noviembre de 2026")], [(40, "25/10 Alquiler"), (550, ">-700,00")], [(40, "Martes, 24 de noviembre de 2026")], [(40, "Luz"), (550, ">-7,00")]])
    assert [m[0] for m in movs] == ["2026-11-30", "2026-11-27", "2026-11-25", "2026-11-24"]


def test_una_linea_del_concepto_que_empieza_por_una_fecha_no_es_el_titulo_de_otro_dia():
    movs, seguro = _solo([[(40, "27/11/2026")], [(40, "Nómina"), (500, ">100,00"), (560, ">100,00")], [(40, "28/11/2026")], [(40, "Pan Falso"), (500, ">-5,00"), (560, ">95,00")],
                          [(40, "01/11/2026 Factura contrato")], [(40, "Cine"), (500, ">-10,00"), (560, ">85,00")]])
    assert [m[0] for m in movs] == ["2026-11-27", "2026-11-28", "2026-11-28"] and not seguro  # podría serlo: que lo mire una persona


def test_un_titulo_de_dia_que_no_se_reconoce_no_deja_sus_movimientos_en_el_dia_de_antes():
    _movs, seguro = _solo([[(40, "Lunes 30 de noviembre de 2026")], [(40, "Pan Falso"), (500, ">-4,20"), (560, ">95,80")], [(40, "Viernes 27 de noviembre de 2026 - 2 mov.")],
                           [(40, "Cine"), (500, ">-10,00"), (560, ">100,00")], [(40, "Martes 24 de noviembre de 2026")], [(40, "Nómina"), (500, ">110,00"), (560, ">110,00")]])
    assert not seguro


def test_martes_no_es_marzo():
    movs, _seguro = _solo([[(40, "Miércoles 25 de noviembre de 2026")], [(40, "Pan Falso"), (500, ">-4,20"), (560, ">95,80")],
                           [(40, "Martes 24 de noviembre de 2026")], [(40, "Nómina"), (500, ">100,00"), (560, ">100,00")]])
    assert [m[0] for m in movs] == ["2026-11-25", "2026-11-24"]


def test_un_concepto_que_empieza_por_una_fecha_no_tapa_el_titulo_del_dia():
    _movs, seguro = _solo([[(40, "Martes, 3 de marzo de 2026")], [(40, "01/11 Factura"), (500, ">899,68"), (560, ">2.607,93")], [(40, "Saldo Tienda"), (500, ">-6,38"), (560, ">2.601,55")],
                           [(40, "01/11 Factura"), (500, ">-1.718,79"), (560, ">882,76")]])
    assert not seguro


def test_una_fecha_repetida_debajo_de_cada_movimiento_no_gana_al_titulo_del_dia():
    movs = [[(40, c), (500, f">{i}"), (560, f">{s}")] for c, i, s in (("Pan Falso", "-4,20", "85,80"), ("Cine", "-10,00", "90,00"), ("Nómina", "100,00", "100,00"))]
    _movs, seguro = _solo([[(40, "Martes, 3 de marzo de 2026")], *(f for m in movs for f in (m, [(40, "01/11/2026 Factura")]))])
    assert not seguro


def test_las_fechas_pueden_ir_pegadas_a_la_derecha():
    filas = [DDAB, ["28 September 2026", "Rent", "-500.00", "500.00"], ["2 Oct 2026", "Cafe", "-10.00", "490.00"], ["15 November 2026", "Power", "-20.00", "470.00"]]
    *_x, leido, _prueba = _lee(dibuja([[(40, 100, "Date"), *tabla(100, [40, 165, -470, -550], [["", *filas[0][1:]]]), *tabla(114, [-125, 165, -470, -550], filas[1:])]]))
    assert [m["date"] for m in leido.movs] == ["2026-09-28", "2026-10-02", "2026-11-15"]
    *_x, leido, _prueba = _lee(dibuja([[(40, 60, "Periodo 01/10/2026 - 31/10/2026"), (40, 100, "Date"), *tabla(100, [40, 165, -470, -550], [["", *filas[0][1:]]]),
                                        *tabla(114, [-125, 165, -470, -550], [["13/10", *filas[1][1:]], ["14/10", *filas[2][1:]]])]]))
    assert [m["date"] for m in leido.movs] == ["2026-10-13", "2026-10-14"]


def test_una_tarjeta_con_tantos_pagos_como_compras_no_se_da_por_comprobada():
    filas = [DDAB, ["20 Feb 2026", "INVENTED BOOKS", "20.00", "270.00"], ["01 Mar 2026", "PAYMENT THANK YOU", "-250.00", "20.00"]]
    for titulo in ("Your credit card statement", "Credit card"):
        *_x, prueba = _cuatro(filas, titulo)
        assert prueba["al_reves"] and not prueba["seguro"]


def test_un_periodo_que_puede_ser_de_enero_o_de_marzo():
    filas = [DDAB, ["01/04", "Shop A", "-10.00", "990.00"], ["02/03", "Shop B", "-20.00", "970.00"], ["02/04", "Shop C", "-30.00", "940.00"]]
    *_x, leido, _prueba = _cuatro(filas, "Statement period 01/03/2026 - 02/04/2026")  # el orden de las filas lo aclara
    assert [m["date"] for m in leido.movs] == ["2026-01-04", "2026-02-03", "2026-02-04"]
    _p, dudas, _leido, _prueba = _cuatro([DDAB, ["02/03", "Shop B", "-20.00", "970.00"], ["02/04", "Shop C", "-30.00", "940.00"]], "Statement period 01/03/2026 - 02/04/2026")
    assert "fecha" in dudas  # y si no, se pregunta
    *_x, leido, _prueba = _cuatro(filas, "Statement date: 02/05/2026")
    assert [m["date"] for m in leido.movs] == ["2026-01-04", "2026-02-03", "2026-02-04"]


def test_una_fecha_en_el_concepto_no_quita_el_sitio_a_la_de_su_columna():
    filas = [["Description", "Date", "Amount", "Balance"], ["CARD PAYMENT REF", "13/03/2026", "-10.00", "990.00"], ["SUPERMARKET", "14/03/2026", "-20.00", "970.00"]]
    *_x, leido, _prueba = _lee(dibuja([[*tabla(100, [40, 300, -470, -550], filas), (200, 114, "01/02/2026")]]))
    assert [m["date"] for m in leido.movs] == ["2026-03-13", "2026-03-14"]


def test_un_codigo_alineado_no_es_la_fecha_valor():
    movs, _seguro = _solo([[(40, "Zut"), (300, "Periodo: 01/03/2026 - 31/03/2026")], *([(40, f"0{5 + i}/03"), (100, t), (380, f"03-{15 + i}"), (500, f">{a}"), (560, f">{b}")]
                           for i, (t, a, b) in enumerate([("Pan Falso", "-5,00", "95,00"), ("Cine Nada", "-10,00", "85,00"), ("Bizum", "15,00", "100,00")]))])
    assert [m[0] for m in movs] == ["2026-03-05", "2026-03-06", "2026-03-07"]


def test_un_saldo_nuevo_sin_importe_que_se_entienda_se_ve():
    filas = [DDAB, ["13/03/2026", "Shop A", "-10.00", "990.00"], ["14/03/2026", "Shop B", "-20.00", "970.00"]]
    *_x, leido, prueba = _cuatro([*filas, ["", "Shop C", "3OO.00", "940.00"]])
    assert leido.incompletas and not prueba["seguro"]
    *_x, prueba = _cuatro([*filas, ["", "Carried over", "", "970.00"]])
    assert prueba["seguro"]


@pytest.mark.parametrize("como", ["-{} DR", "({}) DR"])
def test_decir_dos_veces_que_es_un_gasto_no_lo_vuelve_ingreso(como):
    *_x, leido, _prueba = _cuatro([DDAB, *([f"{13 + i}/03/2026", "Shop", como.format(a), como.format(b)] for i, (a, b) in enumerate([("10.00", "110.00"), ("20.00", "130.00"), ("30.00", "160.00")]))])
    assert [(m["amount"], m["balance"]) for m in leido.movs] == [(-10.0, -110.0), (-20.0, -130.0), (-30.0, -160.0)]


def test_una_columna_de_importes_que_se_llama_valor():
    *_x, leido, _prueba = _lee(dibuja([tabla(100, [40, 110, -500], [["Fecha", "Concepto", "Valor"], ["13/03/2026", "Pan Falso", "-4,20"], ["14/03/2026", "Luz", "-60,00"]])]))
    assert [m["amount"] for m in leido.movs] == [-4.2, -60.0]


def test_numeros_sin_fin_y_miles_de_palabras_o_de_saldos_no_tumban_nada():
    largos = [["13/03/2026", "Test", "1.00", "9" * 310 + ".00"], ["", "Test", "1" * 4301 + ".00", ""]]
    for f in largos:
        try:
            _cuatro([DDAB, ["12/03/2026", "Test", "10.00", "10.00"], f])
        except ParseError:
            pass
    t = time.monotonic()
    linea = [tabla_pdf.Palabra(0, 20, 100, 4, "Fecha"), tabla_pdf.Palabra(30, 50, 100, 4, "Importe"), *(tabla_pdf.Palabra(100 + 2 * i, 101 + 2 * i, 100, 4, "a") for i in range(3000))]
    tabla_pdf._cabecera([tabla_pdf.Linea(1, 100, 4, linea), tabla_pdf.Linea(1, 105, 4, [tabla_pdf.Palabra(100, 102, 105, 4, "x")])])
    ancha = [tabla_pdf.Palabra(0, 5, 100, 1.2, "Fecha"), tabla_pdf.Palabra(8, 15, 100, 1.2, "Importe"), *(tabla_pdf.Palabra(20 + 2 * i, 20.5 + 2 * i, 100, 1.2, "a") for i in range(10_000))]
    assert tabla_pdf._cabecera([tabla_pdf.Linea(1, 100, 1.2, ancha)] * 3) == (0, [])
    saldos = [tabla_pdf.Linea(1, 10.0 * i, 8, [tabla_pdf.Palabra(40 + 40 * k, 70 + 40 * k, 10.0 * i, 8, w) for k, w in enumerate((n, "balance", f"{i}.00"))]) for i in range(4000) for n in ("Opening", "Closing")]
    assert len(tabla_pdf._saldos(saldos)) == 200
    assert time.monotonic() - t < 15


def test_un_numero_del_concepto_no_se_pega_al_importe():
    [t] = tabla_pdf._importes([letras_pdf.Palabra(0, 10, 0, 8, "12"), letras_pdf.Palabra(16, 40, 0, 8, "345,00")])
    assert t.texto == "345,00"


def test_otra_tabla_del_documento_se_dice():
    otra = tabla(500, [40, 130, -550], [["Fecha", "Tipo de recibo", "Cargo"], ["05/03/2026", "Recibo pendiente", "33,00"]])
    _p, _d, r, _c = _lee(dibuja([ESPANOL[0] + otra]))
    assert r.fuera == 1 and len(r.movs) == 3


@pytest.mark.parametrize("paginas,como,dice", [
    ([[]], {}, "escaneado"), (ESPANOL, {"clave": True}, "contraseña"), ([[(40, 40, "Carta de bienvenida del 03/01/2026")]], {}, "tabla de movimientos"),
    ([[(40, 40, "Cuenta 000011112222"), *tabla(60, XS[:2] + [-550], [["Fecha", "Concepto", "Importe"], ["03/01/2026", "Uno inventado", "-1,00"]]),
       (40, 200, "Cuenta 000033334444"), *tabla(220, XS[:2] + [-550], [["Fecha", "Concepto", "Importe"], ["04/01/2026", "Dos inventado", "-2,00"]])]], {}, "varias cuentas"),
])
def test_lo_que_no_se_puede_leer_dice_por_que(paginas, como, dice):
    with pytest.raises(ParseError, match=dice) as e:
        lee_tabla(dibuja(paginas, **como))
    assert not re.search(r"inventad|0000|\d,\d\d", str(e.value))


def test_sin_anio_se_supone_el_mas_reciente_y_no_se_da_por_bueno_hasta_confirmarlo():
    filas = lee_tabla(dibuja(_cambia(ESPANOL, "Periodo", None)))[1]
    p, dudas = perfiles.propone(filas)
    r = perfiles.aplica(filas, p, "x")
    c = perfiles.comprueba_pdf(r)
    este = date.today().year
    assert filas.anio in (este - 1, este) and [m["date"] for m in r.movs] == [f"{filas.anio - 1}-12-30", f"{filas.anio - 1}-12-31", f"{filas.anio}-01-02"]
    assert not c["descuadres"] and not c["seguro"] and r.falta_anio and p.anio is None
    r = perfiles.aplica(filas, p.model_copy(update={"anio": 2019}), "x")
    assert [m["date"] for m in r.movs] == ["2018-12-30", "2018-12-31", "2019-01-02"] and perfiles.comprueba_pdf(r)["seguro"]


def test_la_fecha_de_unas_condiciones_al_pie_no_da_el_anio_por_sabido():
    pie = [(40, 720, "Condiciones en vigor desde el 15/01/2019.")]
    filas = lee_tabla(dibuja([_cambia(ESPANOL, "Periodo", None)[0] + pie]))[1]
    assert filas.anio >= 2026


def test_un_29_de_febrero_solo_puede_ser_de_un_anio_bisiesto():
    paginas = _cambia(_cambia(_cambia(ESPANOL, "Periodo", None), "30/12", "28/02"), "31/12", "29/02")
    filas = lee_tabla(dibuja(_cambia(paginas, "02/01", "02/03")))[1]
    p, _dudas = perfiles.propone(filas)
    assert filas.anio % 4 == 0 and perfiles.aplica(filas, p, "x").movs[1]["date"] == f"{filas.anio}-02-29"
    with pytest.raises(ParseError):
        perfiles.aplica(filas, p.model_copy(update={"anio": filas.anio - 1}), "x")


def test_un_saldo_que_no_se_entiende_no_impide_leer_pero_queda_sin_comprobar():
    _p, _d, r, c = _lee(dibuja(_cambia(_cambia(ESPANOL, "SALDO FINAL", None), "2.435,80", "2.43.5,80")))
    assert [m["amount"] for m in r.movs] == [-4.2, 1500, -60] and c["sin_comprobar"] == 1 and not c["seguro"]


COMPRAS = [["Date", "Description", "Amount"], ["20 Feb 2026", "INVENTED BOOKS LONDON", "20.00"], ["", "Foreign fee", "0.00"], ["01 Mar 2026", "PAYMENT THANK YOU", "-250.00"],
           ["05 Mar 2026", "MADE UP RAIL", "71.49"], ["06 Mar 2026", "NOWHERE CAFE", "3.00"]]


@pytest.mark.parametrize("saldos", [True, False])
def test_en_una_tarjeta_las_compras_van_sin_signo(saldos):
    resumen = [(40, 40, "Previous balance"), (200, 40, "250.00"), (40, 52, "New balance"), (200, 52, "94.49")] if saldos else []
    p, dudas, r, c = _lee(dibuja([[*resumen, (40, 70, "Minimum payment due 25.00"), *tabla(100, [40, 110, -550], COMPRAS)]]))
    assert p.tarjeta and "signo" not in dudas and not r.incompletas
    assert [(m["amount"], m["escrito"]) for m in r.movs] == [(-20, "INVENTED BOOKS LONDON Foreign fee"), (250, "PAYMENT THANK YOU"), (-71.49, "MADE UP RAIL"), (-3, "NOWHERE CAFE")]
    assert c["seguro"] is saldos


def test_lo_que_se_debe_tambien_cuadra_al_reves_y_no_se_da_por_comprobado():
    paginas = [[(40, 40, "Previous balance"), (200, 40, "250.00"), (40, 52, "New balance"), (200, 52, "94.49"), *tabla(100, [40, 110, -550], COMPRAS)]]
    p, dudas, _r, c = _lee(dibuja(paginas))
    assert not p.tarjeta and not c["seguro"] and "signo" in dudas
    # con más pagos que compras los signos no llaman la atención: basta con que el papel hable de tarjetas
    pagos = [[(40, 30, "Your credit card statement"), (40, 40, "Previous balance"), (200, 40, "250.00"), (40, 52, "New balance"), (200, 52, "20.00"),
              *tabla(100, [40, 110, -550], [COMPRAS[0], ["20 Feb 2026", "INVENTED BOOKS LONDON", "20.00"], ["01 Mar 2026", "PAYMENT THANK YOU", "-250.00"]])]]
    *_x, c = _lee(dibuja(pagos))
    assert not c["descuadres"] and not c["seguro"]


def test_si_pypdf_cambia_por_dentro_se_dice(monkeypatch):
    monkeypatch.setitem(sys.modules, "pypdf.generic._font", None)
    with pytest.raises(ParseError, match="versión de pypdf"):
        lee_tabla(dibuja(ESPANOL))


# ---------- topes: un PDF hecho para colgar la web ----------

GRANDE = "demasiado grande para ser un extracto"


@pytest.mark.parametrize("tope,valor", [("MAX_PAGINAS", 2), ("MAX_LETRAS", 50), ("MAX_ESCRITURAS", 5), ("MAX_PALABRAS", 20), ("MAX_SEGUNDOS", 0)])
def test_un_pdf_enorme_se_corta(monkeypatch, tope, valor):
    monkeypatch.setattr(letras_pdf, tope, valor)
    with pytest.raises(ParseError, match=GRANDE):
        lee_tabla(dibuja(VARIAS_PAGINAS))


def _un_objeto_mas(pdf: bytes, viejo: bytes, nuevo: bytes) -> bytes:
    """Cambia un trozo del PDF y le quita el índice: pypdf busca los objetos por su cuenta."""
    assert viejo in pdf
    return pdf[:pdf.index(b"xref\n")].replace(viejo, nuevo) + b"trailer << /Size 9 /Root 1 0 R >>\nstartxref\n0\n%%EOF"


def test_un_pdf_pequeno_que_al_abrirse_ocupa_mucho_se_rechaza_pronto():
    datos = zlib.compress(b"BT /F1 8 Tf (0) Tj ET\n" * 10_000_000, 9)
    pdf = dibuja([[(40, 40, "x")]])
    contenido = re.search(rb"<< /Length \d+ >>\nstream\n.*?\nendstream", pdf, re.S)[0]
    malo = _un_objeto_mas(pdf, contenido, b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream" % (len(datos), datos))
    assert len(malo) < 1_000_000
    antes = time.monotonic()
    with pytest.raises(ParseError):
        lee_tabla(malo)
    assert time.monotonic() - antes < 20


def test_una_cabecera_con_cien_columnas_de_importes_no_cuelga():
    xs = [30 + i * 5.6 for i in range(100)]
    filas = [["Date", *["Debit", "Credit", "Amount"] * 33], *[["03/01/2026", *["1.00"] * 99]] * 5]
    antes = time.monotonic()
    with pytest.raises(ParseError):
        lee_tabla(dibuja([tabla(60, xs, filas)], cuerpo=1.5))
    assert time.monotonic() - antes < 20


def test_un_formulario_que_se_dibuja_a_si_mismo_no_cuelga():
    pdf = dibuja([[(40, 40, "x")]])
    malo = _un_objeto_mas(pdf, b"/Font << /F1 3 0 R >>", b"/Font << /F1 3 0 R >> /XObject << /X 8 0 R >>")
    forma = b"8 0 obj\n<< /Type /XObject /Subtype /Form /BBox [0 0 9 9] /Resources << /XObject << /X 8 0 R >> >> /Length 11 >>\nstream\n/X Do /X Do\nendstream\nendobj\n"
    malo = malo.replace(b"stream\nBT", b"stream\n/X Do BT").replace(b"trailer", forma + b"trailer")
    antes = time.monotonic()
    with pytest.raises(ParseError):
        lee_tabla(malo)
    assert time.monotonic() - antes < 20


# ---------- el camino entero, por la web ----------

def _sube(c, content: bytes):
    return c.post("/pipeline/upload", files=[("files", ("extracto.pdf", content, "application/pdf"))])


def _movs(s) -> list[tuple]:
    with repo.connect(s.paths.db_path) as conn:
        return conn.execute("SELECT date, amount FROM transactions ORDER BY date").fetchall()


FEBRERO = [[(40, 60, "IBAN ES82 0000 0000 0000 0000 0000"), *tabla(100, [40, 100, -470, -550], [
    ["Fecha", "Concepto", "Importe", "Saldo"], ["", "SALDO ANTERIOR", "", "2.435,80"], ["03/02/2026", "Compra en Panadería Falsa", "-5,80", "2.430,00"],
    ["04/02/2026", "Recibo Agua Imaginaria", "-30,00", "2.400,00"]])]]


def test_web_el_primero_se_confirma_y_el_siguiente_que_cuadra_entra_solo(web):  # noqa: F811
    c, s = web
    destino = _sube(c, dibuja(ESPANOL)).headers["HX-Redirect"]
    pagina = c.get(destino).text
    assert "Los saldos cuadran" in pagina and "Nómina de Empresa Ficticia" in pagina and not _movs(s)
    assert c.post(destino, data={**_formulario(pagina), "banco": "Banco Inventado"}).status_code == 303
    _espera(c)
    assert len(_movs(s)) == 3
    assert "HX-Redirect" not in _sube(c, dibuja(FEBRERO)).headers
    _espera(c)
    assert [round(a, 2) for _d, a in _movs(s)][-2:] == [-5.8, -30]


@pytest.mark.parametrize("viejo,nuevo", [("IBAN ES82 0000 0000 0000 0000 0000", None), ("-30,00", "-31,00"), ("2.400,00", None)])
def test_web_el_siguiente_que_no_se_comprueba_no_entra_solo(web, viejo, nuevo):  # noqa: F811
    c, s = web
    destino = _sube(c, dibuja(ESPANOL)).headers["HX-Redirect"]
    c.post(destino, data=_formulario(c.get(destino).text))
    _espera(c)
    r = _sube(c, dibuja(_cambia(FEBRERO, viejo, nuevo)))
    assert "HX-Redirect" in r.headers and len(_movs(s)) == 3


def test_web_si_no_cuadra_no_se_puede_importar_y_sin_saldos_se_avisa(web):  # noqa: F811
    c, s = web
    destino = _sube(c, dibuja(_cambia(ESPANOL, "-60,00", "-61,00"))).headers["HX-Redirect"]
    pagina = c.get(destino).text
    assert "Los saldos no cuadran" in pagina
    assert c.post(destino, data=_formulario(pagina)).status_code == 200 and not _movs(s)

    sin_saldos = [[*tabla(80, [40, 110, -550], [["Date", "Description", "Amount"], ["13/01/2026", "Shop of Nothing", "-10.00"], ["19/01/2026", "Bar of Nothing", "-4.00"]])]]
    destino = _sube(c, dibuja(sin_saldos)).headers["HX-Redirect"]
    pagina = c.get(destino).text
    assert "no trae saldo" in pagina and "si es de una tarjeta" not in pagina and re.search(r"<strong>entran 0,00.{1,8} y salen 14,00", pagina) and not _movs(s)


def test_web_si_puede_ser_una_tarjeta_pregunta_por_los_signos(web):  # noqa: F811
    c, s = web
    saldos = [(40, 40, "Previous balance"), (200, 40, "250.00"), (40, 52, "New balance"), (200, 52, "94.49")]
    destino = _sube(c, dibuja([[*saldos, *tabla(100, [40, 110, -550], COMPRAS)]])).headers["HX-Redirect"]
    pagina = c.get(destino).text
    assert "si es de una tarjeta" in pagina
    datos = {**_formulario(pagina), "cuenta": "Tarjeta inventada", "tarjeta": "1", "invertir": "1"}  # lo que dice el aviso
    assert c.post(destino, data=datos).status_code == 303
    _espera(c)
    assert [a for _d, a in _movs(s)] == [-20, 250, -71.49, -3]


def test_web_sin_anio_lo_pregunta_y_cada_fichero_lleva_el_suyo(web):  # noqa: F811
    c, s = web
    sin_anio = _cambia(ESPANOL, "Periodo", None)
    destino = _sube(c, dibuja(sin_anio)).headers["HX-Redirect"]
    pagina = c.get(destino).text
    datos = _formulario(pagina)
    assert "Mira el año" in pagina and int(datos["anio"]) >= 2026
    sin_decirlo = c.post(destino, data={k: v for k, v in datos.items() if k != "anio"})
    assert "Falta decir de qué año es" in sin_decirlo.text and not _movs(s)
    assert c.post(destino, data={**datos, "anio": "2024"}).status_code == 303
    _espera(c)
    assert [d for d, _a in _movs(s)] == ["2023-12-30", "2023-12-31", "2024-01-02"]
    assert "HX-Redirect" in _sube(c, dibuja(_cambia(sin_anio, "Compra", "Gasto"))).headers  # el año de uno no vale para el siguiente


@pytest.mark.parametrize("paginas,como,dice", [([[]], {}, "escaneado"), (ESPANOL, {"clave": True}, "contraseña")])
def test_web_lo_que_no_se_lee_se_dice_y_no_se_guarda(web, paginas, como, dice):  # noqa: F811
    c, s = web
    r = _sube(c, dibuja(paginas, **como))
    assert dice in r.text and "HX-Redirect" not in r.headers and not _movs(s)
    assert not [f for f in s.paths.excel_dir.rglob("*") if f.is_file()]

"""El «Extracto de cuentas personales» en PDF del Santander. Todo inventado, generado al vuelo."""

import re
from datetime import datetime

import openpyxl
import pytest

from moooney.db import repo
from moooney.ingest.load import balance_gaps, ingest_directory
from moooney.ingest.parse_santander import ParseError, inspect_file
from moooney.ingest.upload import excel_name, save_upload

COL = 40  # donde empieza el concepto


def pdf(paginas: list[list[str]], sueltos: bool = False) -> bytes:
    """PDF mínimo en Courier: cada línea entera o, con `sueltos`, cada trozo colocado en su columna."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"]
    hojas = []
    for lineas in paginas:
        ops = []
        for i, linea in enumerate(lineas):
            for m in re.finditer(r"\S+(?: \S+)*", linea) if sueltos else [re.match(r".*", linea)]:
                t = re.sub(r"([\\()])", r"\\\1", m[0])
                ops.append(f"BT /F1 6 Tf 1 0 0 1 {20 + m.start() * 3.6:.2f} {560 - i * 9} Tm ({t}) Tj ET")
        s = "\n".join(ops).encode("cp1252")
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(s), s))
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % len(objs))
        hojas.append(len(objs))
    objs[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(hojas), b" ".join(b"%d 0 R" % h for h in hojas))
    out, xref = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, start=1):
        xref.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    fin = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % x for x in xref)
    return out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, fin)


CABECERA = [
    "1" + " " * 39 + "E X T R A C T O   D E   C U E N T A S   P E R S O N A L E S        FECHA  : 20-05-2025",
    "0" + " " * 37 + "DETALLE DE OPERACIONES REALIZADAS DESDE 12-03-2019 HASTA 15-03-2019",
    " BANCO    : 0049 BANCO INVENTADO               TITULAR   : PERSONA INVENTADA",
    " CUENTA   : 1234567890",
    " MONEDA   : EURO                               DIRECCION : CALLE FALSA 123",
    " TITULO   : CUENTA ONLINE INVENTADA", "",
    "0 FECHA    FECHA    FECHA  COD  FORMU-",
    " OPERACI. VALOR   CONTABLE OPE  LARIO              CONCEPTO                        IMPORTE MVTOS.          SALDO",
]


def mov(op: str, valor: str, contable: str, concepto: str, importe: str, saldo: str = "") -> list[str]:
    primera, *resto = concepto.split("|")
    return [f" {op:8} {valor} {contable} 136".ljust(COL) + f"{primera:52}{importe:>14}{saldo:>24}".rstrip(),
            *(" " * COL + r for r in resto)]


def saldo(texto: str, importe: str) -> str:
    return " " * COL + f"{texto:66}{importe:>24}"


HOJAS = [
    [*CABECERA, saldo("S A L D O   I N I C I A L   A L   12-03-2019", "100,00 H"),
     *mov("13-03-19", "10-03-19", "13-03-19", "TRANSACCION CONTACTLESS EN BAR INVENTADO, CUENCA,|TARJ. :*123456", "6,35 D"),
     *mov("", "11-03-19", "13-03-19", "BIZUM A FAVOR DE PERSONA INVENTADA CONCEPTO:|Cena (sábado)", "5,40 D", "88,25 H"),
     *mov("14-03-19", "14-03-19", "14-03-19", "NOMINA EMPRESA FALSA SL", "1.234,50 H", "1.322,75 H"),
     *mov("", "12-03-19", "14-03-19", "RECIBO LUZ INVENTADA, N RECIBO 0049 1234|REF. 00012", "1.400,00 D")],
    [*CABECERA, *mov("", "14-03-19", "14-03-19", "COMPRA TIENDA FALSA", "10,00 D", "87,25 D"),
     *mov("", "15-03-19", "15-03-19", "TRANSFERENCIA DE PERSONA INVENTADA", "100,00 H"),
     saldo("S A L D O   F I N A L   A L   15-03-2019", "12,75 H"), " " * COL + "FIN DEL EXTRACTO"],
]


@pytest.mark.parametrize("sueltos", [False, True])
def test_se_lee_entero_y_con_sus_saldos(settings, sueltos):
    df = inspect_file(pdf(HOJAS, sueltos), settings.profiles).df
    assert df.date.tolist() == ["2019-03-13", "2019-03-13", "2019-03-14", "2019-03-14", "2019-03-14", "2019-03-15"]
    assert df.value_date.tolist() == ["2019-03-10", "2019-03-11", "2019-03-14", "2019-03-12", "2019-03-14", "2019-03-15"]
    assert df.amount.tolist() == [-6.35, -5.4, 1234.5, -1400, -10, 100]
    assert df.balance.tolist() == [93.65, 88.25, 1322.75, -77.25, -87.25, 12.75]
    assert df.concept.tolist() == [
        "TRANSACCION CONTACTLESS EN BAR INVENTADO, CUENCA, TARJ. :*123456",
        "BIZUM A FAVOR DE PERSONA INVENTADA CONCEPTO: CENA (SÁBADO)", "NOMINA EMPRESA FALSA SL",
        "RECIBO LUZ INVENTADA, N RECIBO 0049 1234 REF. 00012", "COMPRA TIENDA FALSA", "TRANSFERENCIA DE PERSONA INVENTADA"]
    assert set(df.account) == {"****7890"}


@pytest.mark.parametrize("cambia,dice", [
    (lambda h: [[x for x in h[0] if "NOMINA" not in x], h[1]], "no cuadran en la página 2"),  # falta un movimiento
    (lambda h: [[x.replace("5,40 D", "5,41 D") for x in h[0]], h[1]], "no cuadran en la página 1"),
    (lambda h: [h[0], [x for x in h[1] if "F I N A L" not in x]], "los últimos 1 movimientos"),
    (lambda h: [[x for x in h[0] if "I N I C I A L" not in x], h[1]], "antes del saldo inicial"),
    (lambda h: [[x.replace("6,35 D", "") for x in h[0]], h[1]], "sin importe"),
    (lambda h: [[x for x in p if "CUENTA  " not in x] for p in h], "número de la cuenta"),
    (lambda h: [["OTRO DOCUMENTO"]], "no es un «Extracto"),
    (lambda h: [[""]], "escaneado"),
])
def test_si_algo_no_cuadra_no_se_lee_nada_ni_se_enseñan_datos(settings, cambia, dice):
    with pytest.raises(ParseError, match=dice) as e:
        inspect_file(pdf(cambia(HOJAS)), settings.profiles)
    assert not re.search(r"INVENTAD|7890|,\d\d", str(e.value))


def test_pdf_roto(settings):
    with pytest.raises(ParseError, match="dañado"):
        inspect_file(b"%PDF-1.4\nno sigue", settings.profiles)


def test_se_sube_se_importa_y_no_repite_lo_del_excel(tmp_path, settings):
    wb = openpyxl.Workbook()  # el mismo 15 de marzo, en el Excel de siempre, y un día más
    for fila in [["Cuenta", "ES91 0049 0000 0012 3456 7890"], ["Fecha operación", "Fecha valor", "Concepto", "Importe", "Saldo"],
                 [datetime(2019, 3, 16), datetime(2019, 3, 16), "Compra Tienda Falsa", -2.75, 10.0],
                 [datetime(2019, 3, 15), datetime(2019, 3, 15), "Transferencia De Persona Inventada", 100.0, 12.75]]:
        wb.active.append(fila)
    settings.paths.excel_dir.mkdir(parents=True, exist_ok=True)
    wb.save(settings.paths.excel_dir / "a.xlsx")
    contenido = pdf(HOJAS)
    assert excel_name("documento", contenido[:8]) == "documento.pdf"
    assert not save_upload(settings.paths.excel_dir, "falso.pdf", b"PK\x03\x04", settings.profiles).ok
    assert save_upload(settings.paths.excel_dir, "Extracto.PDF", contenido, settings.profiles).saved_as == "Extracto.pdf"
    conn = repo.connect(settings.paths.db_path)
    por = {o.filename: o for o in ingest_directory(settings.paths.excel_dir, conn, settings)}
    assert {o.error for o in por.values()} == {None}
    assert conn.execute("SELECT COUNT(*), COUNT(DISTINCT account) FROM transactions").fetchone()[:] == (7, 1)
    assert balance_gaps(conn) == []

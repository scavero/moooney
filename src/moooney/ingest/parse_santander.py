"""Parser de extractos bancarios (.xlsx y .xls): Santander y, por perfiles, otros bancos.

Filas superiores con titular/IBAN/saldo o con el título del informe, luego una fila
de cabecera y después los movimientos. La cabecera se localiza por sus columnas: la
primera fila en la que casan al menos dos alias del perfil; si a esa fila le falta una
obligatoria, el error dice cuál (nunca valores de celdas). Se prueban los perfiles de
`settings.profiles` en orden (Santander primero, luego `banks:`) y gana el primero que
mapea todas sus columnas obligatorias. Todas las cadenas comparables se normalizan a
minúsculas sin acentos ni espacios dobles.
"""

import re
import unicodedata
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from moooney.config import TARGET_COLUMNS, ParserSettings
from moooney.idioma import _
from moooney.ingest.banks import BUILDERS
from moooney.ingest.banks import clean_concept as clean_concept  # reexportado: lo usan tests y load

TARGET_COLUMNS_FULL = [*TARGET_COLUMNS, "account"]  # las claves de cada movimiento leído

# IBAN: 2 letras + 2 digitos + hasta 30 alfanumericos/espacios. En la cabecera del
# Santander pueden aparecer digitos sueltos detras, por eso luego se recorta.
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9 ]{10,32}")
ISO_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
DMY_RE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")


class ParseError(Exception):
    """Formato de fichero no interpretable. El mensaje nunca contiene valores."""


class HeaderError(ParseError):
    """Ninguna fila tiene las columnas de un perfil: lo más probable es que el fichero no sea un extracto."""


@dataclass
class InspectResult:
    sheet_name: str
    header_row: int  # 1-based, como lo ve el usuario en Excel
    bank: str = "santander"
    mapping: dict[str, str] = field(default_factory=dict)  # destino -> cabecera original
    unmapped: list[str] = field(default_factory=list)
    account_found: bool = False
    incompletas: int = 0  # filas con fecha y sin importe, o al revés: no se cargan
    descartadas: int = 0  # pendientes, rechazadas o anuladas según el propio banco: no han movido dinero
    moneda: str | None = None  # la que lleva escrita o la que dijo la persona; un símbolo si no se sabe de qué país; None si nadie lo dice
    moneda_escrita: str | None = None  # solo lo que pone el fichero
    otra_moneda: int = 0  # filas en una moneda que no es la elegida: no se cargan
    fuera: int = 0  # en un PDF, movimientos de otras tablas del documento: no se cargan
    falta_anio: bool = False  # el PDF no dice de qué año es, y el que llevan las fechas nadie lo ha confirmado
    quiza_tarjeta: bool = False  # el PDF habla de tarjetas de crédito y se ha leído como una cuenta
    es_tarjeta: bool = False  # el PDF dice que es de una tarjeta y se ha leído como una cuenta
    dudosas: int = 0  # en un PDF, movimientos cuya fecha podría ser otra
    extremos: list[tuple[float | None, float | None]] = field(default_factory=list)  # en un PDF, qué saldos inicial y final puede tener
    movs: list[dict] = field(default_factory=list)  # con las claves de TARGET_COLUMNS_FULL; saldo y fecha valor, None si no hay


def normalize_name(value: object) -> str:
    """Minusculas, sin acentos, espacios colapsados y sin puntos/suces de separacion."""
    s = unicodedata.normalize("NFD", str(value))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().strip().strip(":.").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", s)


def _match_header(header: tuple, parser: ParserSettings) -> tuple[dict[str, int], dict[int, str]]:
    """Columnas destino que casan en esta fila (sin exigir las obligatorias)."""
    found_by_index: dict[int, str] = {}
    normalized: list[str | None] = []
    for cell in header:
        if cell is None or (isinstance(cell, str) and not cell.strip()):
            normalized.append(None)
            continue
        normalized.append(normalize_name(cell))
        found_by_index[len(normalized) - 1] = str(cell).strip()

    aliases = {target: {normalize_name(a) for a in al} for target, al in parser.columns.items()}
    mapping: dict[str, int] = {}
    for target, alias_set in aliases.items():
        for idx, name in enumerate(normalized):
            if name is not None and name in alias_set and target not in mapping and idx not in mapping.values():
                mapping[target] = idx
    return mapping, found_by_index


def map_columns(header: tuple, parser: ParserSettings) -> tuple[dict[str, int], dict[int, str]]:
    """Mapea columna destino -> indice de columna, y devuelve {indice: nombre original}."""
    mapping, found_by_index = _match_header(header, parser)
    missing = [c for c in parser.required_columns if c not in mapping]
    if missing:
        raise HeaderError(
            _("faltan columnas obligatorias {faltan}; columnas encontradas en la cabecera: {hay}", faltan=missing, hay=list(found_by_index.values()))
        )
    return mapping, found_by_index


MAX_HEADER_SEARCH = 60


def detect_header(
    rows: list[tuple], profiles: list[ParserSettings]
) -> tuple[ParserSettings, int, dict[str, int], dict[int, str]]:
    """(perfil, índice 0-based de la cabecera, mapeo, nombres originales).

    Para cada perfil, la primera fila en la que casan al menos dos columnas destino es su
    candidata; si le faltan obligatorias se guarda el error más informativo y se sigue.
    """
    best_error: ParseError | None = None
    best_score = -1
    for profile in profiles:
        for i, row in enumerate(rows[:MAX_HEADER_SEARCH]):
            partial, _nombres = _match_header(row, profile)
            if len(partial) < 2:
                continue
            if profile.reject_columns:
                rechazo = {normalize_name(a) for a in profile.reject_columns}
                if any(c is not None and normalize_name(c) in rechazo for c in row):
                    break  # esta cabecera es de otro tipo de extracto: este perfil no la reclama
            try:
                mapping, found = map_columns(row, profile)
            except ParseError as e:
                if len(partial) > best_score:
                    best_score, best_error = len(partial), e
                continue
            return profile, i, mapping, found
    if best_error is not None:
        raise best_error
    raise HeaderError(
        _("no se localizó la fila de cabecera (ninguna fila casa con las columnas de los perfiles {perfiles}); filas leídas: {n}",
          perfiles=[p.name for p in profiles], n=len(rows))
    )


def _iban_valido(iban: str) -> bool:
    return int("".join(str(int(c, 36)) for c in iban[4:] + iban[:4])) % 97 == 1


def extract_account(prelude_rows: list[tuple]) -> str:
    """''****NNNN'' a partir del IBAN de las filas de cabecera, o 'principal'."""
    for row in prelude_rows:
        for cell in row:
            if not isinstance(cell, str):
                continue
            for m in IBAN_RE.finditer(cell.upper()):
                candidate = re.sub(r"[^A-Z0-9]", "", m.group(0))
                if candidate.startswith("ES") and len(candidate) > 24:
                    # El Santander añade digitos sueltos detras del IBAN en la celda
                    candidate = candidate[:24]
                elif not candidate.startswith("ES"):  # lo que venga pegado detrás no es del IBAN: se corta donde cuadren sus dígitos de control
                    candidate = next((c for n in range(len(candidate), 14, -1) if _iban_valido(c := candidate[:n])), candidate)
                if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", candidate):
                    return f"****{candidate[-4:]}"
    return "principal"


CARD_RE = re.compile(r"(?:[*Xx•]{2,}[ -]?)(\d{4})\b|\b\d{4}[ -]?\d{2,4}[*Xx•]{2,}[ -]?[*Xx•]{0,4}[ -]?(\d{4})\b")


def extract_card_account(prelude_rows: list[tuple]) -> str:
    """'tarjeta ****NNNN' con los 4 últimos dígitos de la tarjeta si el extracto los enseña
    enmascarados antes de la cabecera; si no, 'tarjeta'. Nunca guarda el número entero."""
    for row in prelude_rows:
        for cell in row:
            if isinstance(cell, str):
                m = CARD_RE.search(cell)
                if m:
                    return f"tarjeta ****{m.group(1) or m.group(2)}"
                entero = re.sub(r"[ -]", "", cell)
                if re.fullmatch(r"\d{16}", entero):
                    return f"tarjeta ****{entero[-4:]}"
    return "tarjeta"


def _comprueba_credito(prelude_rows: list[tuple], account: str, con_divisa: bool) -> None:
    """Las compras de débito ya vienen en la cuenta, y sin divisa ni número podría ser una cuenta sin saldo."""
    if any(isinstance(c, str) and "debito" in normalize_name(c) for row in prelude_rows for c in row):
        raise ParseError(_("es de una tarjeta de débito: sus compras ya vienen en el extracto de la cuenta"))
    if account == "tarjeta" and not con_divisa:
        raise HeaderError(_("no trae saldo ni el número de la tarjeta encima de la tabla, y no se sabe de qué es"))


def parse_amount(value: object) -> float:
    """Importe a float. Acepta numericos y texto estilo es-ES: 1.234,56 €."""
    if isinstance(value, bool):
        raise ParseError(_("importe no válido"))
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace("\u00a0", " ")
    s = re.sub(r"(?i)\s?(eur|€)", "", s).replace(" ", "").replace("\u2212", "-")
    if not s:
        raise ParseError(_("importe vacío"))
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s:
        # Unico punto: miles si el grupo final tiene 3 digitos y hay varios grupos
        if re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
            s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        raise ParseError(_("no entiendo el importe")) from None


def parse_date_value(value: object) -> str:
    """Fecha a ISO YYYY-MM-DD. Acepta celdas de fecha y texto dd/mm/yyyy o ISO."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    m = DMY_RE.fullmatch(s)
    if m:
        d, mo, y = (int(g) for g in m.groups())
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            raise ParseError(_("fecha no válida")) from None
    m = ISO_DATE_RE.fullmatch(s)
    if m:
        try:
            return date(*(int(g) for g in m.groups())).isoformat()
        except ValueError:
            raise ParseError(_("fecha no válida")) from None
    raise ParseError(_("fecha con formato no reconocido"))


OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # .xls binario (Excel 97-2003)


MAX_CELDAS = 20_000_000  # todas las filas de Excel con unas 20 columnas


def _read_rows_xls(content: bytes, parser: ParserSettings) -> tuple[str, list[tuple]]:
    """Filas de un .xls antiguo con xlrd. Las celdas de fecha pasan a datetime, como en openpyxl."""
    try:
        return _filas_xls(content, parser)
    except ParseError:
        raise
    except Exception as e:  # uno roto falla de muchas formas (XLRDError, struct.error, IndexError, AssertionError…)
        raise ParseError(_("el .xls no se puede leer: {motivo}", motivo=e or type(e).__name__)) from None


def _filas_xls(content: bytes, parser: ParserSettings) -> tuple[str, list[tuple]]:
    import xlrd

    wb = xlrd.open_workbook(file_contents=content, on_demand=True)
    try:
        names = wb.sheet_names()
        if parser.sheet and parser.sheet not in names:
            raise ParseError(_("hoja no encontrada: {hoja}", hoja=repr(parser.sheet)))
        sheet_name = parser.sheet or names[0]
        ws = wb.sheet_by_name(sheet_name)

        def valor(c):
            if c.ctype == xlrd.XL_CELL_DATE:
                return xlrd.xldate_as_datetime(c.value, wb.datemode)
            if c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                return None
            if c.ctype == xlrd.XL_CELL_ERROR:
                return None
            return c.value

        rows = [tuple(valor(c) for c in ws.row(i)) for i in range(ws.nrows)]
    finally:
        wb.release_resources()
    return sheet_name, rows


def _read_rows(path: Path | bytes, parser: ParserSettings) -> tuple[str, list[tuple]]:
    """Filas de la hoja. `path` puede ser el contenido del fichero (subidas desde la web).

    Se decide por el contenido, no por la extensión: un .xls de verdad (OLE) va por xlrd y un
    .xlsx renombrado a .xls, por openpyxl.
    """
    content = path if isinstance(path, bytes) else path.read_bytes()
    if content.startswith(OLE_MAGIC):
        return _read_rows_xls(content, parser)
    path = BytesIO(content)
    with warnings.catch_warnings():
        # Los Excel del banco vienen sin estilo por defecto y openpyxl avisa cada vez
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        wb = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_name = parser.sheet or wb.sheetnames[0]
        if parser.sheet and parser.sheet not in wb.sheetnames:
            raise ParseError(_("hoja no encontrada: {hoja}", hoja=repr(parser.sheet)))
        ws = wb[sheet_name]
        rows, celdas = [], 0
        for row in ws.iter_rows(values_only=True):
            celdas += len(row) or 20  # las filas que se salta el fichero llegan vacías: «r=2000000000» también llenaba la memoria. openpyxl rellena los huecos: con una celda en la última columna de cada fila, 100 KB ocupan varios GB
            if celdas > MAX_CELDAS:
                raise ParseError(_("la hoja es demasiado grande para ser un extracto"))
            rows.append(row)
    finally:
        wb.close()
    return sheet_name, rows


def inspect_file(path: Path | bytes, parser: ParserSettings | list[ParserSettings]) -> InspectResult:
    """Parsea devolviendo tambien los metadatos que enseña el comando inspect.

    Acepta un perfil o la lista de perfiles (`settings.profiles`): gana el primero que
    reconoce la cabecera.
    """
    from moooney.ingest import parse_pdf  # aquí: estos módulos importan de este
    from moooney.ingest.valores import codigo_de, una_moneda

    path = path if isinstance(path, bytes) else path.read_bytes()
    if path.startswith(b"%PDF-"):
        return parse_pdf.inspect_pdf(path)
    profiles = [parser] if isinstance(parser, ParserSettings) else list(parser)
    by_sheet: dict[str | None, tuple[str, list[tuple]]] = {}
    for p in profiles:
        if p.sheet not in by_sheet:
            by_sheet[p.sheet] = _read_rows(path, p)
    # detect_header necesita filas de la hoja de cada perfil: se agrupan por hoja
    chosen = None
    error: ParseError | None = None
    for sheet, (sheet_name, rows) in by_sheet.items():
        try:
            profile, header_idx, mapping_idx, found_by_index = detect_header(
                rows, [p for p in profiles if p.sheet == sheet]
            )
        except ParseError as e:
            error = error or e
            continue
        chosen = (profile, sheet_name, rows, header_idx, mapping_idx, found_by_index)
        break
    if chosen is None:
        assert error is not None
        raise error
    profile, sheet_name, rows, header_idx, mapping_idx, found_by_index = chosen
    parser = profile
    if parser.account == "iban":
        account = extract_account(rows[:header_idx])
    elif parser.account == "card":
        account = extract_card_account(rows[:header_idx])
        _comprueba_credito(rows[:header_idx], account, "currency" in mapping_idx)
    else:
        account = parser.account
    build_concept = BUILDERS[parser.concept_builder]

    def cell(row: tuple, target: str):
        idx = mapping_idx.get(target)
        return None if idx is None or idx >= len(row) else row[idx]

    # solo en las cuentas: en una tarjeta puede ser la moneda de la compra y no la del importe
    divisa = next((i for i, n in found_by_index.items() if normalize_name(n) in ("divisa", "moneda")), None) if parser.account != "card" else None
    divisas = set()
    records, incompletas = [], 0
    for offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if all(c is None or (isinstance(c, str) and not c.strip()) for c in row):
            continue
        raw_date, raw_amount = cell(row, "date"), cell(row, "amount")
        if raw_date in (None, "") or raw_amount in (None, ""):
            incompletas += (raw_date in (None, "")) != (raw_amount in (None, ""))
            continue  # separadores, totales y textos sueltos
        try:
            iso_date = parse_date_value(raw_date)
            raw_vdate = cell(row, "value_date")
            iso_vdate = parse_date_value(raw_vdate) if raw_vdate not in (None, "") else None
            raw_balance = cell(row, "balance")
            amount = parse_amount(raw_amount)
            balance = parse_amount(raw_balance) if raw_balance not in (None, "") else None
        except ParseError as e:
            # con los mismos títulos que el Santander pero sin IBAN es de otro banco, que escribe las fechas a su manera
            clase = HeaderError if account == "principal" else ParseError
            raise clase(_("{motivo} en la fila {n} de la hoja «{hoja}»; descarga otra vez el extracto del banco", motivo=e, n=offset, hoja=sheet_name)) from None
        if divisa is not None and divisa < len(row):
            divisas.add(row[divisa])
        records.append(
            {
                "date": iso_date,
                "value_date": iso_vdate,
                "concept": build_concept(cell(row, "concept"), cell(row, "operation")),
                "amount": amount,
                "balance": balance,
                "account": account,
            }
        )

    try:
        moneda = una_moneda(set(map(codigo_de, divisas))) or "EUR"
    except ParseError as e:
        raise (HeaderError if account == "principal" else ParseError)(str(e)) from None
    result = InspectResult(
        sheet_name=sheet_name,
        header_row=header_idx + 1,
        bank=parser.name,
        mapping={t: found_by_index[i] for t, i in sorted(mapping_idx.items())},
        unmapped=[
            n for idx, n in found_by_index.items() if idx not in mapping_idx.values()
        ],
        account_found=parser.account == "iban" and account != "principal",
        moneda=moneda,
        moneda_escrita=moneda,
        movs=records,
        incompletas=incompletas,
    )
    return result


def parse(path: Path | str, settings: object) -> list[dict]:
    """Parsea el Excel y devuelve sus movimientos, con las claves de TARGET_COLUMNS_FULL.

    Acepta un Settings completo o directamente su ParserSettings.
    """
    profiles = getattr(settings, "profiles", None)
    if profiles is None:
        if not isinstance(settings, ParserSettings):
            raise TypeError("se espera Settings o ParserSettings")
        profiles = [settings]
    return inspect_file(Path(path), profiles).movs

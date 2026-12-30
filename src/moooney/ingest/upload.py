"""Extractos subidos desde la web: se validan y se guardan en la carpeta de entrada.

Los de un banco que aún no se conoce esperan en `POR_REVISAR`, donde la vigilancia no mira, a que se confirme en la web cómo se
leen: nada entra en la base antes.


Después la ingesta normal los trata igual que si el usuario los hubiera copiado a mano, así que
la deduplicación por hash de fichero y por huella de movimiento sigue valiendo.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from moooney.idioma import _
from moooney.ingest.detect import EXCEL_SUFFIXES, list_excel_files, sha256_file

MAX_BYTES = 20 * 1024 * 1024  # un extracto de varios años ocupa bastante menos
# Firmas de los formatos: .xlsx es un zip, .xls un documento OLE.
MAGIC = {".xlsx": (b"PK\x03\x04",), ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"PK\x03\x04"), ".pdf": (b"%PDF-",)}
BINARIOS = (b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"%PDF-")
TEXTO = {".csv", ".ofx", ".qfx", ".qif", ".xml", ".xls", ".sta", ".940", ".mt940", ".n43", ".q43", ".c43", ".aeb", ".csb", ".txt"}  # .xls: muchos bancos llaman así a una tabla HTML o a un CSV
POR_REVISAR = ".por-revisar"
UNSAFE = re.compile(r"[^\w.\- ()]+", re.UNICODE)


@dataclass
class UploadResult:
    filename: str
    saved_as: str | None = None  # nombre en la carpeta; None si no se guardó
    message: str = ""
    revisar: str | None = None  # hash con el que espera en POR_REVISAR
    otra: str | None = None  # código de su moneda, si no es la de estas cuentas

    @property
    def ok(self) -> bool:
        return self.saved_as is not None


def safe_name(filename: str) -> str:
    """Solo el nombre (nunca una ruta), sin caracteres raros. Lo que quede vacío pasa a 'extracto'."""
    name = Path(filename.replace("\\", "/")).name
    stem, dot, ext = name.rpartition(".")  # ".xlsx" a secas: Path lo toma por fichero oculto sin extensión
    stem, suffix = (stem, dot + ext.lower()) if dot else (name, "")
    stem = UNSAFE.sub("_", stem).strip(" ._") or "extracto"
    return stem[:100] + suffix


MAX_UNZIPPED = 200 * 1024 * 1024  # un extracto real descomprimido no llega ni a unos pocos MB


def _xlsx_sano(content: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            # un zip diseñado para ocupar muchísimo al abrirse (zip bomb) se rechaza antes de leerlo
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
                return False
            return "xl/workbook.xml" in z.namelist() and z.testzip() is None
    except Exception:  # un zip roto falla de muchas formas (BadZipFile, zlib.error, NotImplementedError…): todas son «dañado»
        return False


def excel_name(filename: str, head: bytes) -> str:
    """Nombre con extensión de extracto para lo que llega por «Compartir»: algunas apps lo mandan sin extensión
    (p. ej. «documento»); se deduce de los primeros bytes y save_upload lo valida igual."""
    if Path(filename).suffix.lower() in EXCEL_SUFFIXES:
        return filename
    for suffix in (".xls", ".xlsx", ".pdf"):  # .xls primero: su firma OLE es exclusiva; PK es .xlsx
        if head.startswith(MAGIC[suffix][0]):
            return (Path(filename).stem or "compartido") + suffix
    if head and not Path(filename).suffix and all(8 < b < 127 for b in head.removeprefix(b"\xef\xbb\xbf")):  # texto: lo dirá el contenido
        return (Path(filename).stem or "compartido") + ".csv"
    return filename


def _texto_sano(content: bytes) -> bool:
    from moooney.ingest.parse_santander import ParseError
    from moooney.ingest.tablas import texto

    try:
        return any(c.isdigit() for c in texto(content))
    except ParseError:
        return False


def save_upload(excel_dir: Path, filename: str, content: bytes, profiles: list | None = None, conn=None) -> UploadResult:
    """Guarda un extracto subido en `excel_dir`. No pisa nada: si ya hay un fichero idéntico no lo
    duplica, y si el nombre está ocupado por otro contenido añade (2), (3)…"""
    name = safe_name(filename or "")
    suffix = Path(name).suffix
    if suffix not in EXCEL_SUFFIXES:
        return UploadResult(filename, message=_("no es un Excel, un CSV, un PDF ni un extracto Norma 43, OFX, QIF, MT940 o CAMT.053 (.xml)"))
    if not content:
        return UploadResult(filename, message=_("está vacío"))
    if len(content) > MAX_BYTES:
        return UploadResult(filename, message=_("ocupa más de {n} MB", n=MAX_BYTES // (1024 * 1024)))
    if not (content.startswith(MAGIC.get(suffix, ())) or suffix in TEXTO and not content.startswith(BINARIOS) and _texto_sano(content)):
        return UploadResult(filename, message=_("el contenido no es lo que dice su extensión"))
    if content.startswith(b"PK\x03\x04") and not _xlsx_sano(content):
        # Un fichero roto en la carpeta haría fallar todas las importaciones siguientes.
        return UploadResult(filename, message=_("el Excel está dañado o incompleto; descárgalo otra vez del banco"))

    if profiles is not None:
        # ¿Se entiende? Se comprueba en memoria, antes de escribir nada en la carpeta: un fichero
        # ilegible se quedaría «pendiente» para siempre.
        from moooney.ingest.leer import leer_extracto
        from moooney.ingest.load import MonedaDudosa, OtraMoneda, moneda_del_extracto
        from moooney.ingest.parse_santander import HeaderError, ParseError
        from moooney.ingest.perfil import Mezcla, busca_cabecera
        from moooney.ingest.tablas import lee_tabla

        nada = _("no parece un extracto: no encuentro ninguna tabla con fechas e importes")
        try:
            r = leer_extracto(content, profiles, conn)
            if conn is not None:
                moneda_del_extracto(conn, r, hashlib.sha256(content).hexdigest())
            # leído, pero sin que el fichero diga de qué cuenta es: que lo confirme la persona, no se mezclen dos
            dudoso = not r.account_found and r.bank not in {p.name for p in profiles if p.account != "iban"}
        except HeaderError as e:  # las columnas que faltan solo le sirven a quien configura los perfiles
            logging.getLogger(__name__).warning("%s: %s", filename, e)
            if conn is None:
                return UploadResult(filename, message=_("no parece un extracto de un banco que conozca"))
            dudoso = True
        except (Mezcla, MonedaDudosa) as e:
            if conn is None:
                return UploadResult(filename, message=str(e))
            dudoso, nada = True, _("no lo puedo leer: {motivo}", motivo=e) if isinstance(e, MonedaDudosa) else nada
        except OtraMoneda as e:
            return UploadResult(filename, message=str(e), revisar=_aparta(excel_dir, name, content), otra=e.codigo)
        except ParseError as e:
            return UploadResult(filename, message=_("no lo puedo leer: {motivo}", motivo=e))
        if dudoso and conn is not None and not _importado(conn, content):
            try:
                busca_cabecera(lee_tabla(content)[1])
            except ParseError:
                return UploadResult(filename, message=nada)
            return UploadResult(filename, message=_("de un banco que aún no conozco"), revisar=_aparta(excel_dir, name, content))
    return guarda(excel_dir, filename, name, content)


def _importado(conn, content: bytes) -> bool:
    return conn.execute("SELECT 1 FROM imports WHERE sha256 = ?", (hashlib.sha256(content).hexdigest(),)).fetchone() is not None


def _aparta(excel_dir: Path, name: str, content: bytes) -> str:
    carpeta = excel_dir / POR_REVISAR
    carpeta.mkdir(parents=True, exist_ok=True)
    for f in carpeta.iterdir():  # los que nadie terminó de revisar no se quedan para siempre
        if time.time() - f.stat().st_mtime > 86400:
            f.unlink(missing_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    descarta(excel_dir, digest)
    (carpeta / f"{digest}_{name}").write_bytes(content)
    return digest


def por_revisar(excel_dir: Path, digest: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    return next((excel_dir / POR_REVISAR).glob(f"{digest}_*"), None)


def descarta(excel_dir: Path, digest: str) -> None:
    if f := por_revisar(excel_dir, digest):
        f.unlink(missing_ok=True)


def acepta(excel_dir: Path, digest: str) -> UploadResult:
    """Pasa a la carpeta de entrada un extracto ya confirmado."""
    f = por_revisar(excel_dir, digest)
    if f is None:
        return UploadResult("", message="ese extracto ya no está; súbelo otra vez")
    name = f.name.split("_", 1)[1]
    r = guarda(excel_dir, name, name, f.read_bytes())
    f.unlink(missing_ok=True)
    return r


def guarda(excel_dir: Path, filename: str, name: str, content: bytes) -> UploadResult:
    suffix = Path(name).suffix
    excel_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    for existing in list_excel_files(excel_dir):
        if existing.stat().st_size == len(content) and sha256_file(existing) == digest:
            return UploadResult(filename, saved_as=existing.name, message=_("ya estaba en la carpeta como {fichero}", fichero=existing.name))

    target = excel_dir / name
    n = 2
    while target.exists():
        target = excel_dir / f"{Path(name).stem} ({n}){suffix}"
        n += 1
    # Se escribe con otra extensión y se renombra: la vigilancia de la carpeta nunca ve medio fichero.
    partial = target.with_name(target.name + ".part")
    partial.write_bytes(content)
    partial.replace(target)
    return UploadResult(filename, saved_as=target.name, message=_("guardado"))

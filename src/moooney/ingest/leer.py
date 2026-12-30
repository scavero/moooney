"""Leer un extracto, sea del banco que sea. La única puerta de entrada: la usan la carga, la web, la vigilancia y la terminal.

1. Si este fichero ya se confirmó en «Importar», como se confirmó.
2. PDF del Santander, OFX y CAMT.053, que se comprueban solos.
3. Excel de los bancos de config/settings.yaml.
4. Un banco aprendido, si la cabecera es idéntica.

Si no, HeaderError: hay que enseñárselo a moooney en «Importar».
"""

import hashlib
import sqlite3
from pathlib import Path

from moooney.config import ParserSettings
from moooney.ingest import perfil as perfiles
from moooney.ingest.formatos import lee_formato
from moooney.ingest.parse_pdf import MAGIC as PDF_MAGIC
from moooney.ingest.parse_santander import HeaderError, InspectResult, inspect_file
from moooney.ingest.tablas import EXCEL_MAGIC, lee_tabla


def leer_extracto(origen: Path | bytes, bancos: list[ParserSettings], conn: sqlite3.Connection | None) -> InspectResult:
    content = origen if isinstance(origen, bytes) else origen.read_bytes()
    if conn is not None and (p := perfiles.del_fichero(conn, hashlib.sha256(content).hexdigest())):
        hoja, filas = lee_tabla(content)
        return perfiles.aplica(filas, p, hoja=hoja)
    if content.startswith(PDF_MAGIC):
        return inspect_file(content, bancos)
    if r := lee_formato(content):
        return r
    if content.startswith(EXCEL_MAGIC):
        try:
            return inspect_file(content, bancos)
        except HeaderError as e:
            error = e
    else:
        error = HeaderError("no es de un banco que conozca; súbelo en «Importar» para enseñárselo")
    hoja, filas = lee_tabla(content)
    if conn is not None and (p := perfiles.conocido(conn, filas)):
        return perfiles.aplica(filas, p, hoja=hoja)
    raise error

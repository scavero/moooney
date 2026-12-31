"""Detección y hash de los extractos pendientes de importar."""

import hashlib
from pathlib import Path

EXCEL_SUFFIXES = {".xlsx", ".xls", ".pdf", ".csv", ".ofx", ".qfx", ".qif", ".xml", ".sta", ".940", ".mt940", ".n43", ".q43", ".c43", ".aeb", ".csb", ".txt"}

MAX_BYTES = 20 * 1024 * 1024  # un extracto de varios años ocupa bastante menos
MAX_UNZIPPED = 200 * 1024 * 1024  # un extracto real descomprimido no llega ni a unos pocos MB


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def list_excel_files(directory: Path) -> list[Path]:
    """Extractos del directorio, ordenados por nombre."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError(f"no existe el directorio: {directory}")
    return sorted(
        p for p in directory.iterdir()
        # «~$extracto.xlsx» es el fichero de bloqueo que deja Excel con el libro abierto, no un extracto
        # ni un enlace: quien pueda dejar ficheros aquí no tiene por qué poder leer con él los de otra carpeta
        if p.is_file() and not p.is_symlink() and p.suffix.lower() in EXCEL_SUFFIXES and not p.name.startswith("~$")
    )

"""Los documentos se enlazan entre sí: que ningún enlace relativo apunte a un fichero o a un apartado que no está."""

import re
from pathlib import Path
from urllib.parse import unquote

RAIZ = Path(__file__).parents[1]
# [texto](destino) y los href/src/srcset del HTML que llevan los README
ENLACE = re.compile(r"\]\(\s*<?([^)\s>]+)|\b(?:href|src|srcset)=\"([^\"\s]+)")


def _sin_codigo(texto: str) -> str:
    return re.sub(r"`[^`\n]*`", "", re.sub(r"^ *```.*?^ *```", "", texto, flags=re.S | re.M))


def _anclas(fichero: Path) -> set[str]:
    """Las de GitHub: minúsculas, sin signos, guiones por espacios y -1, -2… si se repiten."""
    texto = re.sub(r"^ *```.*?^ *```", "", fichero.read_text("utf-8"), flags=re.S | re.M)
    vistas: dict[str, int] = {}
    anclas = set()
    for titulo in re.findall(r"^#{1,6} +(.*?) *#* *$", texto, re.M):
        titulo = re.sub(r"<[^>]+>|\[([^]]*)\]\([^)]*\)", r"\1", titulo)
        ancla = re.sub(r"[^\w\- ]", "", titulo.lower()).replace(" ", "-")
        n = vistas.get(ancla, 0)
        vistas[ancla] = n + 1
        anclas.add(f"{ancla}-{n}" if n else ancla)
    return anclas


def test_los_enlaces_relativos_de_los_documentos_existen():
    documentos = [*RAIZ.glob("*.md"), *RAIZ.glob("docs/**/*.md"), *RAIZ.glob(".github/**/*.md")]
    rotos, mirados = [], 0
    for doc in documentos:
        for a, b in ENLACE.findall(_sin_codigo(doc.read_text("utf-8"))):
            enlace = a or b
            if re.match(r"[a-z]+:|//|/", enlace):  # direcciones de fuera o de la app
                continue
            ruta, _, ancla = enlace.partition("#")
            destino = doc.parent / unquote(ruta) if ruta else doc
            mirados += 1
            if not destino.exists() or (ancla and destino.suffix == ".md" and unquote(ancla) not in _anclas(destino)):
                rotos.append(f"{doc.relative_to(RAIZ)}: {enlace}")
    assert mirados > 50 and not rotos, rotos

#!/usr/bin/env python3
"""Cambia por datos inventados los datos reales que iban a entrar en un commit. Este repositorio es público.

Se activa una vez por clon: git config core.hooksPath .githooks
  --commit        líneas añadidas al commit: las corrige en el fichero y lo para, para revisar y repetir
  --mensaje FICH  mensaje del commit: lo corrige y sigue
  --todo          todo lo versionado: solo avisa (lo usa el CI)

Reconoce por su forma IBAN, tarjetas, DNI y correos personales válidos. Los nombres, contratos, referencias, saldos e
importes reales salen de una lista propia de cada equipo, .git/info/datos-reales: solo huellas, y nunca se sube. La
renueva cada día la orden de `git config anonimiza.genera`, que escribe líneas «tipo<TAB>valor». Nunca imprime el dato.
"""

import hashlib
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from moooney.llm.anonymize import _IBAN  # noqa: E402

FUERA = re.compile(r"(^|/)uv\.lock$|\.min\.js$|\.svg$")
EJEMPLOS = {"ES9121000418450200051332"}  # el IBAN de muestra de la documentación pública
RELLENO = re.compile(r"(\d)\1{4}|1234567|2345678")  # números que a la vista son inventados
CORREO = re.compile(r"[\w.+-]+@(?:gmail|hotmail|outlook|yahoo|icloud|live)\.\w+", re.I)
DNI = re.compile(r"\b[XYZ\d]\d{7}[A-Z]\b")
NUMERO = re.compile(r"(?<!\d)\d(?:[ .-]?\d){6,}(?!\d)")
IMPORTE = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:\.\d{3})+(?=,)|\d+)[.,]\d{1,2}(?![\d.,]\d|\d)")
FECHA = re.compile(r"\b(?:(\d{4})-(\d\d)-(\d\d)|(\d\d)/(\d\d)/(\d{4}))\b")
PALABRA = re.compile(r"[^\W\d_]+")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout.decode("utf-8", "replace")


def llano(s: str) -> str:
    return unicodedata.normalize("NFKD", s.upper()).encode("ascii", "ignore").decode()


def huella(tipo: str, valor: str) -> str:
    return hashlib.sha256(f"{tipo}|{valor}".encode()).hexdigest()[:16]


def _iban(s: str) -> bool:
    s = re.sub(r"[ -]", "", s)
    s = s[:24] if s.startswith("ES") else s  # si le sigue una palabra en mayúsculas, el patrón se la lleva
    if s in EJEMPLOS or RELLENO.search(s):
        return False
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def _tarjeta(d: str) -> bool:
    if len(d) not in (15, 16) or d[0] not in "3456" or RELLENO.search(d):
        return False
    return sum(sum(divmod(int(c) * (1 + i % 2), 10)) for i, c in enumerate(reversed(d))) % 10 == 0


def _dni(s: str) -> bool:
    n = s[:-1].translate(str.maketrans("XYZ", "012"))
    return not RELLENO.search(s) and "TRWAGMYFPDXBNJZSQVHLCKE"[int(n) % 23] == s[-1]


def limpia(linea: str, lista: set[str], inventados: dict[str, float]) -> tuple[str, list[str]]:
    """La línea con lo real cambiado y qué se cambió. `inventados` hace que un importe se cambie siempre por el mismo."""
    visto: list[str] = []
    fechas = ["-".join((m[1], m[2], m[3]) if m[1] else (m[6], m[5], m[4])) for m in FECHA.finditer(linea)]

    def cambia(texto, regex, tipo, es_real, nuevo):
        def uno(m):
            if not es_real(m[0]):
                return m[0]
            visto.append(tipo)
            return nuevo(m[0])

        return regex.sub(uno, texto)

    def ceros(s):
        return re.sub(r"\d", "0", s)

    def numero(s):
        partes = [re.sub(r"\D", "", s), *re.split(r"\D", s)]
        return _tarjeta(partes[0]) or any(len(p) > 6 and huella("num", p) in lista for p in partes)

    def valor(s):
        return f"{float(s.replace('.', '').replace(',', '.') if ',' in s else s):.2f}"

    def importe(s):
        return huella("imp", valor(s)) in lista or any(huella("mov", f"{f} {valor(s)}") in lista for f in fechas)

    def otro(s):
        v = inventados.setdefault(valor(s), 111.11 * (len(inventados) + 1))
        return f"{v:.2f}".replace(".", "," if "," in s else ".")

    linea = cambia(linea, _IBAN, "IBAN", _iban, ceros)
    linea = cambia(linea, NUMERO, "tarjeta, contrato o referencia", numero, ceros)
    linea = cambia(linea, DNI, "DNI", _dni, lambda s: "00000000T")
    linea = cambia(linea, CORREO, "correo", lambda s: True, lambda s: "persona@ejemplo.es")
    linea = cambia(linea, IMPORTE, "importe", importe, otro)
    if not lista:
        return linea, visto
    palabras, i, trozos, fin = list(PALABRA.finditer(linea)), 0, [], 0
    while i < len(palabras):
        for n in range(min(6, len(palabras) - i), 1, -1):
            if huella("nom", " ".join(llano(p[0]) for p in palabras[i:i + n])) in lista:
                a, b = palabras[i].start(), palabras[i + n - 1].end()
                trozos += [linea[fin:a], "PERSONA INVENTADA" if linea[a:b].isupper() else "Persona Inventada"]
                visto.append("nombre")
                fin, i = b, i + n
                break
        else:
            i += 1
    return "".join(trozos) + linea[fin:], visto


def lista_del_equipo() -> set[str]:
    f = Path(git("rev-parse", "--git-path", "info/datos-reales").strip())
    orden = subprocess.run(["git", "config", "anonimiza.genera"], capture_output=True, text=True).stdout.strip()
    if orden and (not f.exists() or time.time() - f.stat().st_mtime > 86400):
        try:
            r = subprocess.run(orden, shell=True, capture_output=True, text=True, timeout=90)
            filas = [x.split("\t", 1) for x in r.stdout.splitlines() if "\t" in x] if r.returncode == 0 else []
        except subprocess.TimeoutExpired:
            filas = []
        if filas:
            f.write_text("\n".join(sorted({huella(*x) for x in filas})), encoding="utf-8")
            f.chmod(0o600)
        else:
            print("anonimiza: no he podido renovar la lista de datos reales.", file=sys.stderr)
    if not f.exists():
        print("anonimiza: sin lista de datos reales; solo miro IBAN, tarjetas, DNI y correos.", file=sys.stderr)
        return set()
    return set(f.read_text(encoding="utf-8").split())


def anadidas() -> dict[str, set[int]]:
    """Fichero → números de las líneas que añade el commit."""
    out: dict[str, set[int]] = {}
    for f in git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").split("\0"):
        if f and not FUERA.search(f):
            for m in re.finditer(r"^@@ \S+ \+(\d+)(?:,(\d+))? @@", git("diff", "--cached", "-U0", "--", f), re.M):
                out.setdefault(f, set()).update(range(int(m[1]), int(m[1]) + int(m[2] or 1)))
    return out


def main(modo: str, *resto: str) -> int:
    lista, inventados, hay = lista_del_equipo(), {}, False
    if modo == "--mensaje":
        f = Path(resto[0])
        pares = [limpia(x, lista, inventados) for x in f.read_text(encoding="utf-8").split("\n")]
        if any(v for _, v in pares):
            f.write_text("\n".join(x for x, _ in pares), encoding="utf-8")
            print("anonimiza: he cambiado datos reales en el mensaje del commit.", file=sys.stderr)
        return 0
    raiz = Path(git("rev-parse", "--show-toplevel").strip())
    commit = modo == "--commit"
    donde = anadidas() if commit else {f: None for f in git("ls-files", "-z").split("\0") if f and not FUERA.search(f)}
    for f, numeros in donde.items():
        try:
            texto = git("show", f":{f}") if commit else (raiz / f).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        lineas, tocado = texto.split("\n"), False
        for i, x in enumerate(lineas, 1):
            if numeros is None or i in numeros:
                lineas[i - 1], visto = limpia(x, lista, inventados)
                for tipo in visto:
                    tocado = hay = True
                    print(f"  {f}:{i}: {tipo}", file=sys.stderr)
        if tocado and commit:
            if subprocess.run(["git", "diff", "--quiet", "--", f"{raiz / f}"]).returncode == 0:
                with (raiz / f).open("w", encoding="utf-8", newline="") as salida:
                    salida.write("\n".join(lineas))
            else:
                print(f"  {f}: tiene cambios sin preparar; corrígelo a mano", file=sys.stderr)
    if hay and commit:
        print("anonimiza: había datos reales y los he cambiado por inventados. Revisa el cambio, pasa las pruebas,\n"
              "haz `git add` y repite el commit.", file=sys.stderr)
    return int(hay)


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8")  # git lo lee como UTF-8; en Windows, Python escribe en cp1252 por una tubería
    sys.exit(main(*sys.argv[1:]))

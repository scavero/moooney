"""De un PDF a líneas de palabras con su sitio en la página. Qué es cada palabra lo decide tabla_pdf.py.

Con `extract_text` de pypdf se pierde dónde empieza cada columna, así que aquí se sigue cada orden de escribir y se mide cada letra con su
fuente. Un PDF puede estar hecho para agotar el equipo: hay un tope de páginas, de letras y de tiempo.
"""

import math
import re
import time
from io import BytesIO
from typing import NamedTuple

from pypdf import PdfReader, apply_configuration

from moooney.idioma import _
from moooney.ingest.parse_santander import ParseError

MAX_PAGINAS = 300
MAX_LETRAS = 2_000_000  # 300 páginas muy llenas
MAX_ESCRITURAS = 200_000  # órdenes de escribir en una página: letra a letra, una muy llena no llega a 20.000
MAX_PALABRAS = 150_000  # lo que cuesta después encontrar la tabla va con ellas
MAX_SEGUNDOS = 45
# lo que pypdf deja abrir y leer de una vez; de serie, 75 MB y dos millones de órdenes
TOPES_PYPDF = {"zlib_maximum_output_length": 30_000_000, "lzw_maximum_output_length": 30_000_000,
               "array_based_stream_maximum_output_length": 30_000_000, "stream_parsing_work_maximum_count": 600_000,
               "page_tree_maximum_entries": 10_000, "xform_maximum_invocations_per_extraction": 500}
_MUEVEN = {b"BT", b"ET", b"Tm", b"Td", b"TD", b"T*", b"'", b'"'}


class Palabra(NamedTuple):
    x0: float
    x1: float
    y: float  # crece hacia abajo
    alto: float
    texto: str


class Linea(NamedTuple):
    pagina: int
    y: float
    alto: float
    palabras: list[Palabra]

    @property
    def texto(self) -> str:
        return " ".join(p.texto for p in self.palabras)


def _por(a: list[float], b: list[float]) -> list[float]:
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


class _Pluma:
    """Sigue las órdenes de una página, y de los formularios que dibuja, y apunta cada palabra escrita con su sitio."""

    def __init__(self, fuentes: dict, limite: float, quedan: int):
        self.fuentes, self.limite, self.quedan = fuentes, limite, quedan
        self.base = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        self.recursos: list = []
        self.fuera: list[tuple] = []  # lo que había al entrar en cada formulario
        self.guardado: list[tuple] = []
        self.fuente, self.cuerpo, self.entre, self.espacio, self.ancho = None, 0.0, 0.0, 0.0, 1.0
        self.avance, self.escrituras = 0.0, 0
        self.trozos: dict[int, list[Palabra]] = {0: [], 1: [], 2: [], 3: []}  # por orientación del texto

    def pagina(self, hoja) -> None:
        self.recursos = [hoja.get("/Resources")]
        hoja.extract_text(visitor_operand_before=self.antes, visitor_operand_after=self.despues)
        if self.quedan < 0 or self.escrituras > MAX_ESCRITURAS or time.monotonic() > self.limite:  # dentro de un formulario, pypdf se traga el error
            raise ParseError(_("el PDF es demasiado grande para ser un extracto"))

    def _formulario(self, operandos):
        xs = (self.recursos[-1] or {}).get("/XObject")
        x = xs.get_object().get(operandos[0]) if xs and operandos else None
        x = x.get_object() if x is not None else None
        return x if x is not None and x.get("/Subtype") == "/Form" else None

    def antes(self, op, operandos, cm, tm) -> None:
        if self.quedan < 0 or self.escrituras > MAX_ESCRITURAS or time.monotonic() > self.limite:
            raise ParseError(_("el PDF es demasiado grande para ser un extracto"))
        if op == b"Do":
            self.fuera.append((self.base, self.recursos[-1], self.fuente, self.cuerpo, self.entre, self.espacio, self.ancho, self.avance))
            if (f := self._formulario(operandos)) is not None:
                suya = [float(n) for n in f.get("/Matrix") or (1, 0, 0, 1, 0, 0)]
                self.base = _por(_por(suya, cm), self.base)
                self.recursos.append(f.get("/Resources") or self.recursos[-1])
            else:
                self.recursos.append(self.recursos[-1])

    def despues(self, op, operandos, cm, tm) -> None:
        def numero(i: int, si_no: float) -> float:
            return float(operandos[i]) if i < len(operandos) and isinstance(operandos[i], (int, float)) else si_no

        if op == b"Do":
            self.base, _r, self.fuente, self.cuerpo, self.entre, self.espacio, self.ancho, self.avance = self.fuera.pop()
            self.recursos.pop()
        elif op == b"q":
            self.guardado.append((self.fuente, self.cuerpo, self.entre, self.espacio, self.ancho))
        elif op == b"Q" and self.guardado:
            self.fuente, self.cuerpo, self.entre, self.espacio, self.ancho = self.guardado.pop()
        elif op == b"Tf" and operandos:
            self.fuente, self.cuerpo = self._fuente(operandos[0]), numero(1, self.cuerpo)
        elif op == b"Tc":
            self.entre = numero(0, 0.0)
        elif op == b"Tw":
            self.espacio = numero(0, 0.0)
        elif op == b"Tz":
            self.ancho = numero(0, 100.0) / 100
        if op in _MUEVEN:
            self.avance = 0.0
        if op == b'"':
            self.espacio, self.entre = numero(0, 0.0), numero(1, 0.0)
        if op in (b"Tj", b"'", b'"') and operandos:
            self._escribe(operandos[-1], _por(tm, _por(cm, self.base)))
        elif op == b"TJ" and operandos and isinstance(operandos[0], list):
            m = _por(tm, _por(cm, self.base))
            for x in operandos[0]:
                if isinstance(x, (int, float)):
                    self.avance -= x / 1000 * self.cuerpo * self.ancho
                else:
                    self._escribe(x, m)

    def _fuente(self, nombre):
        todas = (self.recursos[-1] or {}).get("/Font")
        f = todas.get_object().get(nombre) if todas else None
        f = f.get_object() if f is not None else None
        if f is None:
            return None
        if id(f) not in self.fuentes:
            try:  # aquí: es interno de pypdf y, si un día cambia de sitio, no debe tumbar la aplicación entera
                from pypdf.generic._font import Font
                leida = Font.from_font_resource
            except (ImportError, AttributeError):
                raise ParseError(_("la versión de pypdf instalada no vale para leer este PDF")) from None
            self.fuentes[id(f)] = (leida(f), {}, f)  # la `f`, para que su id no se reutilice
        return self.fuentes[id(f)]

    def _escribe(self, cadena, m: list[float]) -> None:
        self.escrituras += 1
        if self.fuente is None or not isinstance(cadena, (str, bytes)):
            return
        fuente, letras, _f = self.fuente
        codigos = fuente.decode(cadena if isinstance(cadena, bytes) else cadena.get_original_bytes())
        self.quedan -= len(codigos)
        giro = math.degrees(math.atan2(m[1], m[0])) / 90
        derecho = abs(giro - round(giro)) < 0.1  # lo inclinado es una marca de agua
        alto = abs(self.cuerpo) * math.hypot(m[2], m[3])
        texto, desde = "", self.avance

        def apunta():
            if texto and derecho and 1 < alto < 200:
                a, b = ((m[0] * x + m[4], m[1] * x + m[5]) for x in (desde, self.avance))
                lado = round(giro) % 4
                (x0, y), (x1, _y) = ({0: (x, -y), 1: (y, x), 2: (-x, y), 3: (-y, -x)}[lado] for x, y in (a, b))
                if max(abs(x0), abs(x1), abs(y)) < 50_000:
                    self.trozos[lado].append(Palabra(min(x0, x1), max(x0, x1), y, alto, texto))

        for c in codigos:
            if c not in letras:
                escrito, anchos = "".join(fuente.get_unicode_characters(c)), fuente.character_widths
                # `get_advance` mide como un espacio el código 32, que en una fuente de dos bytes es otra letra
                letras[c] = (escrito, (anchos.get(c, anchos["default"]) if escrito.strip() else fuente.get_advance(c, font_size=1.0)) / 1000,
                             fuente.get_spacing(c, character_spacing=0.0, word_spacing=1.0))
            escrito, ancho, es_espacio = letras[c]
            if not escrito.strip():
                apunta()
                texto = ""
            elif not texto:
                desde = self.avance
            texto += escrito.strip()
            paso = (ancho * self.cuerpo + self.entre + self.espacio * es_espacio) * self.ancho
            self.avance += paso
        apunta()


def _lineas(pagina: int, trozos: list[Palabra]) -> list[Linea]:
    """Junta lo que está a la misma altura y, dentro de ella, las letras sueltas que forman una palabra."""
    out: list[Linea] = []
    grupo: list[Palabra] = []

    def cierra():
        palabras: list[Palabra] = []
        for t in sorted(grupo, key=lambda t: t.x0):
            a = palabras[-1] if palabras else None
            if a and t.texto == a.texto and abs(t.x0 - a.x0) < 0.2 * t.alto:
                continue  # negrita hecha escribiendo dos veces
            if a and t.x0 - a.x1 < 0.16 * min(t.alto, a.alto):
                palabras[-1] = Palabra(a.x0, max(a.x1, t.x1), a.y, max(a.alto, t.alto), a.texto + t.texto)
            else:
                palabras.append(t)
        if palabras:
            out.append(Linea(pagina, grupo[0].y, max(p.alto for p in palabras), palabras))

    for t in sorted(trozos, key=lambda t: t.y):
        if grupo and t.y - grupo[0].y > 0.5 * min(t.alto, grupo[0].alto):
            cierra()
            grupo = []
        grupo.append(t)
    cierra()
    return out


def pies(lineas: list[Linea]) -> set[int]:
    """Las líneas (su id) que se repiten en el mismo sitio de casi todas las páginas y no llevan importes: pies, avisos y «página 1 de 3»."""
    def clave(ln: Linea) -> tuple:
        return re.sub(r"\d+", "0", ln.texto), round(ln.palabras[0].x0 / 4)

    paginas = len({ln.pagina for ln in lineas})
    iguales: dict[tuple, list[Linea]] = {}
    for ln in lineas:
        iguales.setdefault(clave(ln), []).append(ln)
    repetidas = [g for g in iguales.values() if paginas > 1 and len({x.pagina for x in g}) >= 0.6 * paginas and max(x.y for x in g) - min(x.y for x in g) < 8]
    return {id(ln) for g in repetidas for ln in g if not re.search(r"\d[.,]\d\d\b|\d[/-]\d", ln.texto)}


def abre(content: bytes) -> PdfReader:
    pdf = PdfReader(BytesIO(content))
    if pdf.is_encrypted and not pdf.decrypt(""):
        raise ParseError(_("el PDF tiene contraseña"))
    if len(pdf.pages) > MAX_PAGINAS:
        raise ParseError(_("el PDF es demasiado grande para ser un extracto"))
    return pdf


def lineas_pdf(content: bytes) -> list[Linea]:
    """Todas las líneas de texto, de arriba abajo. ParseError si el PDF está roto, lleva contraseña, no tiene texto o no se acaba nunca."""
    limite = time.monotonic() + MAX_SEGUNDOS
    lineas: list[Linea] = []
    palabras = 0
    try:
        with apply_configuration(**TOPES_PYPDF):
            pdf, fuentes, quedan = abre(content), {}, MAX_LETRAS
            for n, hoja in enumerate(pdf.pages, start=1):
                pluma = _Pluma(fuentes, limite, quedan)
                pluma.pagina(hoja)
                quedan = pluma.quedan
                # una página apaisada se escribe girada: vale la orientación con más texto, y lo del margen se deja
                nuevas = _lineas(n, max(pluma.trozos.values(), key=lambda ts: sum(len(t.texto) for t in ts)))
                palabras += sum(len(ln.palabras) for ln in nuevas)
                if palabras > MAX_PALABRAS:
                    raise ParseError(_("el PDF es demasiado grande para ser un extracto"))
                lineas += nuevas
    except ParseError:
        raise
    except Exception:  # un PDF roto falla de muchas formas, y el detalle podría llevar texto del extracto
        raise ParseError(_("el PDF está dañado; descárgalo otra vez del banco")) from None
    if not lineas:
        raise ParseError(_("el PDF no tiene texto que se pueda seleccionar: parece escaneado"))
    return lineas

"""La web pública de moooney en GitHub Pages: la página de presentación y una copia estática de la demo.

La presentación (`presentacion.html`) está en inglés en la raíz y en cada otro idioma en su carpeta (`es/`). La demo se hace recorriendo
la web sobre los datos inventados: cada página es un fichero HTML con enlaces relativos, en castellano en `demo/` y entera otra vez en
`demo/en/`; cada una enlaza a la misma en el otro idioma. Antes la demo estaba en la raíz y en `en/`: las secciones tienen allí una
página que lleva a la nueva, y las demás direcciones viejas las reenvía `404.html`.

No hay servidor detrás, así que:
- cada URL de la app (ruta + parámetros) se guarda en un fichero y `static/pages.js` lleva el mapa
  URL → fichero, que `static/snapshot.js` usa para los filtros, los selectores de mes y los gráficos;
- lo que escribe (formularios POST, hx-post) se queda en un aviso de solo lectura;
- se genera en una carpeta temporal con solo la configuración del repo y el entorno limpio: ni
  `data/`, ni `config/rules.local.yaml`, ni `budgets.yaml`, ni claves o URL del proxy pueden colarse.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import tempfile
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from moooney import idioma
from moooney.categorize.taxonomy import load_taxonomy
from moooney.config import config_dir
from moooney.envfile import MANAGED

HERE = Path(__file__).resolve().parent
IMAGENES = HERE.parents[2] / "docs" / "img"  # solo en el repositorio: el paquete instalado no las lleva
SITIO = "https://scavero.github.io/moooney/"

# Solo lo que está en git: nada de rules.local.yaml ni budgets.yaml del usuario.
CONFIG_FILES = ("settings.yaml", "categories.yaml", "rules.yaml", "llm.yaml", "enrichment.yaml")
SEED_PATHS = ("/", "/trends", "/investments", "/transactions", "/merchants", "/recurring", "/budgets", "/goals", "/chat", "/alerts",
              "/report", "/pipeline", "/settings")
PAGE_NAMES = {"/": "index.html"} | {p: p.strip("/") + ".html" for p in SEED_PATHS if p != "/"}
LINK_ATTR = re.compile(r'(href|src)="(/[^"]*)"')
CSS_URL = re.compile(r"""url\((["']?)/static/([^)"']+)\1\)""")
MAX_PAGES = 6000  # por idioma: la demo entera son unas 4.200; por si algún día un enlace se multiplica sin fin


@dataclass
class SnapshotResult:
    pages: int = 0
    assets: int = 0
    missing: set[str] = field(default_factory=set)
    size_bytes: int = 0


def canonical(url: str) -> str:
    """Ruta + parámetros no vacíos, ordenados y sin codificar. Igual que `clave()` en snapshot.js."""
    parts = urlsplit(html.unescape(url))
    pairs = sorted((k, v) for k, v in parse_qsl(parts.query) if v != "")
    return parts.path + ("?" + "&".join(f"{k}={v}" for k, v in pairs) if pairs else "")


def file_for(key: str) -> str:
    if key in PAGE_NAMES:
        return PAGE_NAMES[key]
    path = key.split("?", 1)[0]
    ext = ".csv" if path.endswith(".csv") else ".html"
    stem = re.sub(r"[^a-z0-9]+", "-", path.removesuffix(".csv").lower()).strip("-") or "index"
    return f"{stem}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:10]}{ext}"


def _request_url(key: str) -> str:
    path, _, query = key.partition("?")
    return path + ("?" + urlencode(parse_qsl(query)) if query else "")


def _crawlable(key: str, months: set[str]) -> bool:
    """Páginas que merece la pena guardar: las de los meses con datos."""
    path, _, query = key.partition("?")
    if path.startswith(("/static/", "/pipeline/jobs/")):
        return False
    month = dict(parse_qsl(query)).get("month")
    # meses con datos, o un trimestre o un año (el resumen ya los limita a los que tienen datos)
    return month is None or month in months or re.fullmatch(r"\d{4}(-Q[1-4])?", month) is not None


def _relative_css(css: Path, static_root: Path) -> None:
    """url(/static/...) en los CSS, relativo al propio CSS: en GitHub Pages la raíz es /moooney/."""
    def rel(m: re.Match) -> str:
        target = (static_root / m.group(2)).relative_to(css.parent, walk_up=True)
        return f"url({m.group(1)}{target.as_posix()}{m.group(1)})"
    css.write_text(CSS_URL.sub(rel, css.read_text(encoding="utf-8")), encoding="utf-8")


def build_snapshot(out: Path, *, repo_config: Path | None = None) -> SnapshotResult:
    """Genera la presentación y la demo, en todos los idiomas, en `out` (se vacía antes)."""
    if not IMAGENES.is_dir():
        raise FileNotFoundError(idioma._("La web pública se genera desde el repositorio clonado: falta {carpeta}", carpeta=IMAGENES))
    repo_config, out = (repo_config or config_dir()).resolve(), Path(out).resolve()
    result = SnapshotResult()
    sitios = {codigo: _paginas(codigo, repo_config, result) for codigo in idioma.disponibles()}
    if out.exists():
        shutil.rmtree(out)
    for codigo in sitios:
        _escribe(out / "demo", codigo, sitios, result)
    _presenta(out)
    (out / ".nojekyll").write_text("", encoding="utf-8")
    result.size_bytes = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    return result


def _carpeta(codigo: str) -> str:
    return "" if codigo == idioma.CASTELLANO else f"{codigo}/"


def _presenta(out: Path) -> None:
    """La página de presentación en cada idioma, sus imágenes y lo que lleva las direcciones viejas de la demo a las nuevas."""
    from jinja2 import Environment, FileSystemLoader

    from moooney.web.app import _html

    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
    env.globals.update(_=_html, sitio=SITIO)
    idiomas = idioma.disponibles()
    carpetas = {codigo: "" if codigo == "en" else f"{codigo}/" for codigo in idiomas}
    for codigo, carpeta in carpetas.items():
        raiz = "../" if carpeta else ""
        with idioma.escribe_en(codigo):
            pagina = env.get_template("presentacion.html").render(
                idioma=codigo, idiomas=idiomas, carpetas=carpetas, raiz=raiz, demo=f"{raiz}demo/", demo_idioma=f"{raiz}demo/{_carpeta(codigo)}",
                fin="" if codigo == idioma.CASTELLANO else f"-{codigo}")
        (out / carpeta).mkdir(exist_ok=True)
        (out / carpeta / "index.html").write_text(pagina, encoding="utf-8")
        (out / "img").mkdir(exist_ok=True)
        for imagen in set(re.findall(r"img/([\w.-]+)", pagina)):
            shutil.copy(IMAGENES / imagen, out / "img" / imagen)
    mudanza = env.get_template("mudanza.html")
    for codigo in idiomas:
        with idioma.escribe_en(codigo):
            for vieja in (f"{_carpeta(codigo)}{nombre}" for nombre in PAGE_NAMES.values()):
                if vieja != "index.html":  # la raíz es ahora la presentación
                    (out / vieja).parent.mkdir(exist_ok=True)
                    (out / vieja).write_text(mudanza.render(idioma=codigo, nueva=f"demo/{vieja}", raiz="../" * vieja.count("/")), encoding="utf-8")
    with idioma.escribe_en("en"):
        (out / "404.html").write_text(mudanza.render(idioma="en", nueva="", raiz=SITIO), encoding="utf-8")


def _paginas(codigo: str, repo_config: Path, result: SnapshotResult) -> dict[str, bytes]:
    """{URL: contenido} de la demo en ese idioma."""
    from fastapi.testclient import TestClient

    from moooney.web.app import create_app

    saved_env = {k: os.environ.pop(k) for k in (*MANAGED, "MOOONEY_CONFIG", "MOOONEY_FORCE_DEMO", "MOOONEY_HOME")
                 if k in os.environ}
    os.environ["MOOONEY_OFFLINE"] = "1"
    old_cwd = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="moooney-snapshot-") as tmp:
        work = Path(tmp)
        (work / "config").mkdir()
        (work / "data").mkdir()
        for name in CONFIG_FILES:
            shutil.copy(repo_config / name, work / "config" / name)
        # como si se hubiera elegido en Ajustes: con la variable de entorno, la página diría que está fijado
        (work / "data" / ".env").write_text(f"{idioma.VARIABLE}={codigo}\n", encoding="utf-8")
        os.chdir(work)  # rutas relativas en las páginas (data/excel), nunca las de la máquina
        try:
            app = create_app(Path("config/settings.yaml"), force_demo=True, snapshot=True)
            with TestClient(app) as client:
                return _crawl(client, result)
        finally:
            os.chdir(old_cwd)
            os.environ.pop("MOOONEY_OFFLINE", None)
            os.environ.pop(idioma.VARIABLE, None)
            os.environ.update(saved_env)


def _months(client) -> list[str]:
    return sorted(set(re.findall(r'<option value="(\d{4}-\d{2})"', client.get("/report").text)))


def _seeds(months: list[str]) -> list[str]:
    seeds = list(SEED_PATHS)
    cats = list(load_taxonomy(Path("config/categories.yaml")).category_names)
    for m in months:
        seeds += [f"/?month={m}", f"/budgets?month={m}", f"/report?month={m}", f"/transactions?month={m}"]
        seeds += [f"/transactions?month={m}&category={c}" for c in sorted(cats)]
    seeds += [f"/trends?category={c}" for c in sorted(cats)]
    # trimestres y años: el desplegable de periodo no es un enlace, así que se siembran aquí
    quarters = {f"{m[:4]}-Q{(int(m[5:7]) - 1) // 3 + 1}" for m in months}
    seeds += [f"/?period={k}" for k in sorted(quarters | {m[:4] for m in months})]
    return seeds


def _crawl(client, result: SnapshotResult) -> dict[str, bytes]:
    bodies: dict[str, bytes] = {}
    months = _months(client)
    queue = deque(canonical(s) for s in _seeds(months))
    seen = set(queue)
    while queue and len(bodies) < MAX_PAGES:
        key = queue.popleft()
        r = client.get(_request_url(key), follow_redirects=True)
        if r.status_code != 200:
            result.missing.add(key)
            continue
        bodies[key] = r.content
        if "text/html" not in r.headers.get("content-type", ""):
            continue
        for _, link in LINK_ATTR.findall(r.text):
            k = canonical(link)
            if _crawlable(k, set(months)) and k not in seen:
                seen.add(k)
                queue.append(k)
    return bodies


def _escribe(raiz: Path, codigo: str, sitios: dict[str, dict[str, bytes]], result: SnapshotResult) -> None:
    out, bodies = raiz / _carpeta(codigo), sitios[codigo]
    shutil.copytree(HERE / "static", out / "static")
    for css in (out / "static").rglob("*.css"):
        _relative_css(css, out / "static")
    result.assets += sum(1 for p in (out / "static").rglob("*") if p.is_file())
    manifest = {k: file_for(k) for k in bodies}

    def rewrite(m: re.Match) -> str:
        attr, link = m.groups()
        if link.startswith("/static/"):
            return f'{attr}="{link[1:]}"'
        k = canonical(link)
        if k in manifest:
            return f'{attr}="{html.escape(manifest[k])}"'
        result.missing.add(k)
        return f'{attr}="#" data-falta="1"'

    def en_otro_idioma(texto: str, key: str) -> str:
        """El enlace que deja base.html, a esta misma página; si allí no está (los comercios se llaman de otra forma), a su sección."""
        for otro in sitios.keys() - {codigo}:
            destino = next((k for k in (key, key.partition("?")[0]) if k in sitios[otro]), "/")
            texto = texto.replace(f'href="#idioma-{otro}"', f'href="{"../" if _carpeta(codigo) else ""}{_carpeta(otro)}{file_for(destino)}"')
        return texto.replace('href="#presentacion"', f'href="{presentacion}"')

    presentacion = "../es/index.html#install" if codigo == idioma.CASTELLANO else "../../index.html#install"
    for key, body in bodies.items():
        target = out / manifest[key]
        if manifest[key].endswith(".html"):
            target.write_text(en_otro_idioma(LINK_ATTR.sub(rewrite, body.decode("utf-8")), key), encoding="utf-8")
        else:
            target.write_bytes(body)
    (out / "static" / "pages.js").write_text(
        "window.MOOONEY_PAGES = " + json.dumps(manifest, ensure_ascii=False, sort_keys=True) + ";\n",
        encoding="utf-8",
    )
    result.pages += len(bodies)

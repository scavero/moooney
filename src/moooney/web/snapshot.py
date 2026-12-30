"""Copia estática de la demo para GitHub Pages: recorre la web sobre los datos inventados y guarda
cada página como un fichero HTML con enlaces relativos. En castellano en la raíz y, en su carpeta (`en/`), una copia entera en
cada uno de los demás idiomas; cada página enlaza a la misma en los otros.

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
    """Genera la web estática de la demo, en todos los idiomas, en `out` (se vacía antes)."""
    repo_config, out = (repo_config or config_dir()).resolve(), Path(out).resolve()
    result = SnapshotResult()
    sitios = {codigo: _paginas(codigo, repo_config, result) for codigo in idioma.disponibles()}
    if out.exists():
        shutil.rmtree(out)
    for codigo in sitios:
        _escribe(out, codigo, sitios, result)
    (out / ".nojekyll").write_text("", encoding="utf-8")
    result.size_bytes = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    return result


def _carpeta(codigo: str) -> str:
    return "" if codigo == idioma.CASTELLANO else f"{codigo}/"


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
        return texto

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

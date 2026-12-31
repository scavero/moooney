# Publicar una versión

`release.yml` hace el trabajo al empujar una etiqueta: pasa las pruebas, sube la imagen a ghcr y, si está activado, el paquete a PyPI.

> [!WARNING]
> La imagen se sube con **cada etiqueta `v*`** que se empuje, sin más permisos. Solo PyPI espera a la variable del paso 3.

## Una sola vez

1. **PyPI, quién puede publicar.** Con la [cuenta creada](https://pypi.org/account/register/), el correo confirmado y el segundo factor puesto, en
   [pypi.org/manage/account/publishing](https://pypi.org/manage/account/publishing/), *Add a new pending publisher*, pestaña GitHub:

   | Campo | Valor |
   |---|---|
   | PyPI Project Name | `moooney` |
   | Owner | `scavero` |
   | Repository name | `moooney` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   Esto no reserva el nombre: queda reservado al publicar la primera versión. El 30-12-2026 estaba libre.
2. **GitHub, el entorno.** *Settings → Environments → New environment*, `pypi`. Marca *Required reviewers* y ponte tú: cada publicación
   en PyPI te pedirá el visto bueno.
3. **GitHub, el interruptor.** *Settings → Secrets and variables → Actions → Variables → New repository variable*: `PUBLICAR_EN_PYPI`, con
   valor `si`. Sin ella, los trabajos de PyPI salen en gris (omitidos), no en rojo.
4. **ghcr.** Hecho: la imagen es pública desde la 2.8.0.

## Cada versión

1. Sube `version` en `pyproject.toml`, ejecuta `uv lock` y escribe `CHANGELOG.md`. Tras etiquetarla, añádela en
   `tests/bases/genera.py` y ejecútalo: así se comprueba que desde ella se puede subir a las siguientes.
2. `git tag v2.8.0 && git push origin v2.8.0`. Si la etiqueta y `pyproject.toml` no dicen lo mismo, no se publica nada.
3. Comprueba la firma: `gh attestation verify oci://ghcr.io/scavero/moooney:2.8.0 --owner scavero`.

En PyPI una versión publicada no se puede cambiar: si sale mal, se retira (*yank*) y se publica la siguiente.

## Textos para los README

Pégalos cuando funcionen los dos primeros comandos; hasta entonces, no. Sustituyen al apartado entero, hasta la frase de la guía.
La imagen ya está publicada (2.8.0) y en los README: falta solo lo de PyPI.

### README.md

````markdown
## Get started

**With [uv](https://docs.astral.sh/uv/)**, on Windows, Linux or macOS (on a Mac with an Intel processor, use Docker). It installs
Python for you; keep uv up to date (`uv self update`, or your package manager):

```bash
uvx moooney web
```

**With Docker**, on a PC or a 64-bit Raspberry Pi (a download of about 90 MB). In Windows PowerShell, type `curl.exe` instead
of `curl`:

```bash
curl -o compose.yml https://raw.githubusercontent.com/scavero/moooney/main/docs/compose.yml
docker compose up -d
```

**From the source code:** `git clone https://github.com/scavero/moooney.git`, then `uv run moooney web` inside the folder.

Open http://127.0.0.1:8765. You will see the demo until you import your first statement; then it goes away.
````

### README.es.md

````markdown
## Empezar

**Con [uv](https://docs.astral.sh/uv/)**, en Windows, Linux o macOS (en un Mac con Intel, usa Docker). Instala Python por su
cuenta; ten uv al día (`uv self update`, o tu gestor de paquetes):

```bash
uvx moooney web
```

**Con Docker**, en un PC o en una Raspberry Pi de 64 bits (una descarga de unos 90 MB). En Windows PowerShell, escribe
`curl.exe` en lugar de `curl`:

```bash
curl -o compose.yml https://raw.githubusercontent.com/scavero/moooney/main/docs/compose.yml
docker compose up -d
```

**Desde el código:** `git clone https://github.com/scavero/moooney.git` y, dentro de la carpeta, `uv run moooney web`.

Abre http://127.0.0.1:8765. Mientras no haya datos tuyos verás la demo; al importar tu primer extracto, desaparece.
````

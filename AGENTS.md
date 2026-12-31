# Cómo trabajar en moooney

Normas para quien toque el código, persona o agente de IA. El porqué está en [docs/DISENO.md](docs/DISENO.md) y los diagramas,
en [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md): actualízalos si cambia una etapa, una tabla o lo que sale del equipo.
Ambos documentos tienen copia en inglés (ARCHITECTURE.md y DESIGN.md): se cambian a la vez, y `test_docs_idiomas.py` avisa si sus apartados se separan.

## Reglas que no se saltan

1. **Ningún dato real en git.** Ni en commits, ni en pruebas, ni en documentación, ni en capturas. `data/`, `reports/`, `.env`
   y los YAML propios están ignorados: comprueba `git status` antes de cada commit. Los ejemplos son siempre inventados.
2. **El anonimizador, activo.** Tras clonar, `git config core.hooksPath .githooks`. En cada commit cambia por inventados los
   datos de tu base que reconoce y se para para que lo revises. No lo saltes con `--no-verify`. No ve cifras redondeadas en
   prosa ni nombres de comercio: esos los evitas tú.
3. **Claves y direcciones, fuera del código.** Van en el entorno o en `data/.env`. Las reglas con comercios propios van en
   `config/rules.local.yaml`, no en `config/rules.yaml`.
4. **A un modelo no va nada crudo.** Solo claves de comercio limpias y totales; lo exacto está en DISENO.md, «Modelos». Todo pasa
   por `src/moooney/llm/` y queda en `llm_calls`. Las consultas a Internet pasan por `enrich/` y quedan en `web_calls`.
   Ampliar lo que sale es una decisión que se discute antes en un issue.
5. **Primero el cálculo, luego el modelo.** Ninguna cifra que se enseña la calcula ni la escribe un modelo.
6. **Repetir no duplica.** Ejecutar algo dos veces sobre el mismo extracto deja la base igual.

## Código

- Python 3.15 con `uv`. SQLite con la biblioteca estándar, sin ORM ni frameworks de agentes. Antes de añadir una
  dependencia, mira si basta con lo que hay.
- En español: código, commits y documentación, salvo los nombres técnicos habituales (`date`, `amount`, `flow_type`). El README va en inglés (`README.md`) y en castellano (`README.es.md`): se cambian los dos a la vez.
- Un texto que se ve en la web o en la terminal se escribe con `_("…")` o `ngettext`, con los huecos entre llaves, y se traduce en `idiomas/<código>/LC_MESSAGES/moooney.po`.
  Cifras, fechas y meses, con `dinero.py` e `idioma.py`. `test_idioma.py` falla si algo se queda sin traducir. Cómo, en ARQUITECTURA.md, «Idiomas».
- Funciona en Windows, Linux y macOS: rutas con `pathlib` y UTF-8 explícito al leer y escribir. La integración
  continua pasa las pruebas en los tres.
- `uv run ruff check .` y `uv run pytest` en verde antes de cada commit. Un tema por commit.
- Las pruebas crean sus datos en `tmp_path`. Un fallo corregido deja una prueba que falla sin el arreglo.
- Arregla la causa en el código común, no cada página por su lado.
- El esquema de la base está en `src/moooney/db/schema.sql`. Si lo cambias, sube `ESQUEMA` en `db/repo.py`: así se copia la base antes de tocarla. Los cambios de versión van en `CHANGELOG.md`.

## Interfaz

- Fraunces para títulos y Work Sans para texto. Peso 400 para leer, 500 para cifras, 700 u 800 para destacar.
- Un color dominante y un acento, en variables de `static/app.css`. Ningún color fijo fuera de ahí: el modo oscuro los cambia.
- Contraste mínimo de 4,5:1 en todo el texto, controles de 40 px y espacios en múltiplos de 8 px.
- Poco texto y claro. Lo largo se pliega. Cada cambio se mira en móvil, en escritorio y en modo oscuro.

## Dónde está cada cosa

| Carpeta de `src/moooney/` | Qué hace |
|---|---|
| `ingest/` | Lee los extractos, evita repetidos y vigila la carpeta |
| `categorize/` | Del concepto del banco a una categoría |
| `analytics/` | Cálculos: recurrentes, previsión, presupuestos, avisos, metas, solvencia, inversiones |
| `llm/` | Todo lo que habla con un modelo, y el filtro previo |
| `enrich/` | Consultas opcionales a Internet |
| `chat/`, `report/` | El asistente *Pregunta* y el informe del mes |
| `web/` | Páginas, trabajos en segundo plano, acceso y, en `snapshot.py`, la web pública: presentación y demo estática |
| `idioma.py`, `idiomas/` | En qué idioma se escriben textos, cifras y fechas |
| `db/` | Esquema, consultas, memoria de cálculos y copias |
| `config.py`, `defecto/` | Dónde están la configuración y los datos. `defecto/` son copias de los YAML de serie de `config/`, para que el paquete la lleve dentro: al cambiar o añadir uno allí, cópialo aquí |

Lo que se mueve en el README y en la página de presentación se genera: `docs/img/portada.py` (qué es moooney), `cifras.py`, `tiras.py` (separadores con la «o») y `graba.py` (la app en uso, con la demo).
Si cambia una pantalla que sale en los clips, se vuelve a grabar.

Para probar sin datos propios: `uv run moooney demo` y `uv run moooney web --demo --reload`.

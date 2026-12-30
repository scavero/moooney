"""Rellenado de claves normalizadas y utilidades de consulta por clave."""

import sqlite3

from moooney.categorize.normalize import FALLBACK_KEY, clean_concept, con_tema, keys_version
from moooney.db import repo
from moooney.db.backup import antes_de_actualizar


def backfill_clean_keys(conn: sqlite3.Connection) -> int:
    """Calcula concept_clean donde falte y aplica la memoria de comercios a los movimientos
    sin categoría. Devuelve cuántas claves calculó."""
    rows = conn.execute(
        "SELECT id, concept FROM transactions WHERE concept_clean IS NULL OR concept_clean = ''"
    ).fetchall()
    with conn:
        conn.executemany(
            "UPDATE transactions SET concept_clean = ? WHERE id = ?",
            [(clean_concept(c), i) for i, c in rows],
        )
    _rebuild_if_stale(conn)
    apply_merchant_memory(conn)
    if rows:
        repo.overrides_por_nota(conn)
    return len(rows)


def _rebuild_if_stale(conn: sqlite3.Connection) -> None:
    """Tras cambiar la normalización o la sal, las claves guardadas ya no casan con las nuevas:
    se recalculan una vez (migrando la memoria de comercios) y se apunta la versión."""
    v = keys_version()
    row = conn.execute("SELECT value FROM meta WHERE key = 'keys_version'").fetchone()
    if row is not None and row[0] == v:
        return
    if conn.execute("SELECT 1 FROM transactions WHERE concept_clean IS NOT NULL LIMIT 1").fetchone():
        rebuild_clean_keys(conn)
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('keys_version', ?)", (v,))


def apply_merchant_memory(conn: sqlite3.Connection) -> int:
    """Un movimiento nuevo de un comercio ya conocido hereda su categoría de `merchants`.

    La cascada solo pregunta por claves sin memoria; sin este paso, lo que se importa después de
    categorizar un comercio se quedaba sin categoría para siempre. Devuelve filas actualizadas.
    """
    with conn:
        cur = conn.execute(
            """
            UPDATE transactions SET
                category = m.category, subcategory = m.subcategory,
                flow_type = m.flow_type, confidence = m.confidence
            FROM merchants m
            WHERE m.key = transactions.concept_clean
              AND transactions.category IS NULL AND m.category IS NOT NULL
            """
        )
    repo.mark_card_settlements(conn)  # puede haber entrado una liquidación de tarjeta, y lo que sigue sin categoría ya tiene su clave
    return cur.rowcount


def rebuild_clean_keys(conn: sqlite3.Connection) -> tuple[int, int]:
    """Recalcula concept_clean de TODAS las filas (tras cambiar la normalización).

    Si una clave antigua tenía entrada en merchants y la nueva no, se copia la
    entrada (fuente y confianza incluidas): las correcciones del usuario no se
    pierden por renombrar la clave. Si la clave antigua se divide en varias (una
    por destinatario de transferencia), todas heredan la entrada: nada cambia de
    categoría al reconstruir y el usuario afina después cada parte. Salvo lo que sale de «SIN CLAVE», donde
    había cosas sin relación entre sí, y los Bizum que pasan a tener tema (`con_tema`), que antes no se podían
    distinguir: vuelven a quedar por categorizar. También los Bizum sin tema, si no los puso el usuario: su regla cambió en la 2.8.
    Las inversiones identificadas se guardan por clave: también pasan a la nueva.
    Devuelve (filas_cambiadas, claves_migradas).
    """
    rows = conn.execute("SELECT id, concept, concept_clean FROM transactions").fetchall()
    cambios: list[tuple[str, int]] = []
    renombres: dict[str, set[str]] = {}
    sueltos: list[tuple[int]] = []
    for r in rows:
        nueva = clean_concept(r["concept"])
        if nueva != r["concept_clean"]:
            cambios.append((nueva, r["id"]))
            if r["concept_clean"] == FALLBACK_KEY or con_tema(nueva):
                sueltos.append((r["id"],))
            elif r["concept_clean"]:
                renombres.setdefault(r["concept_clean"], set()).add(nueva)
    migradas = 0
    if cambios:
        antes_de_actualizar(conn)
    with conn:
        conn.executemany("UPDATE transactions SET concept_clean = ? WHERE id = ?", cambios)
        conn.executemany("UPDATE transactions SET category = NULL, subcategory = NULL, flow_type = NULL,"
                         " confidence = NULL WHERE id = ?", sueltos)
        if conn.execute("DELETE FROM merchants WHERE key IN ('BIZUM ENVIADO', 'BIZUM RECIBIDO') AND source IS NOT 'user'").rowcount:
            conn.execute("UPDATE transactions SET category = NULL, subcategory = NULL, flow_type = NULL, confidence = NULL"
                         " WHERE concept_clean IN ('BIZUM ENVIADO', 'BIZUM RECIBIDO') AND concept_clean NOT IN (SELECT key FROM merchants)")
        for vieja, nuevas in renombres.items():
            conn.executemany(
                "INSERT OR IGNORE INTO investments (key, state, ref, code, name, candidates, updated_at)"
                " SELECT ?, state, ref, code, name, candidates, updated_at FROM investments WHERE key = ?",
                [(nueva, vieja) for nueva in sorted(nuevas)])
            conn.execute("DELETE FROM investments WHERE key = ? AND key NOT IN (SELECT concept_clean FROM transactions"
                         " WHERE concept_clean IS NOT NULL)", (vieja,))
            old = conn.execute("SELECT * FROM merchants WHERE key = ?", (vieja,)).fetchone()
            if old is None:
                continue
            for nueva in sorted(nuevas):
                existe = conn.execute("SELECT 1 FROM merchants WHERE key = ?", (nueva,)).fetchone()
                if existe is None:
                    conn.execute(
                        "INSERT INTO merchants (key, category, subcategory, flow_type, source,"
                        " confidence, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (nueva, old["category"], old["subcategory"], old["flow_type"],
                         old["source"], old["confidence"], old["updated_at"]),
                    )
                    migradas += 1
                conn.execute(
                    "UPDATE transactions SET category = ?, subcategory = ?, flow_type = ?,"
                    " confidence = ? WHERE concept_clean = ? AND category IS NULL",
                    (old["category"], old["subcategory"], old["flow_type"], old["confidence"], nueva),
                )
        # Entradas de memoria cuya clave ya no usa ninguna transaccion: fuera.
        # Las de source=user ya se copiaron a la clave nueva en el bucle anterior.
        conn.execute(
            "DELETE FROM merchants WHERE key NOT IN (SELECT DISTINCT concept_clean FROM"
            " transactions WHERE concept_clean IS NOT NULL)"
        )
        conn.execute(
            "DELETE FROM merchant_embeddings WHERE key NOT IN (SELECT key FROM merchants)"
        )
    return len(cambios), migradas


def key_stats(conn: sqlite3.Connection) -> list[dict]:
    """Agregados por clave de comercio: nunca conceptos crudos sueltos."""
    cur = conn.execute(
        """
        SELECT t.concept_clean AS key, COUNT(*) AS n, SUM(t.amount) AS total,
               AVG(t.amount) AS avg_amount,
               m.category AS category, m.source AS source, m.confidence AS confidence
        FROM transactions t
        LEFT JOIN merchants m ON m.key = t.concept_clean
        WHERE t.concept_clean IS NOT NULL
        GROUP BY t.concept_clean
        ORDER BY n DESC, total ASC
        """
    )
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

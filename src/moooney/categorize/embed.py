"""Embeddings para heredar categorías entre claves parecidas.

Si una clave nueva tiene similitud coseno > 0.92 con una clave ya clasificada
por user o rule, hereda su categoría con source=embedding. Las claves ya
clasificadas por Clef o LLM no sirven de referencia: podrían arrastrar errores.
"""

import math
import sqlite3
from array import array
from collections.abc import Sequence

from moooney.llm.anonymize import assert_safe_state
from moooney.llm.client import LLMClient

DEFAULT_THRESHOLD = 0.92


def _to_blob(vector: Sequence[float]) -> bytes:
    return array("f", vector).tobytes()  # float32, como siempre se han guardado


def _from_blob(blob: bytes) -> Sequence[float]:
    return array("f", blob)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    denom = math.hypot(*a) * math.hypot(*b)
    return math.sumprod(a, b) / denom if denom else 0.0


EMBED_BATCH = 64


def embed_keys(
    client: LLMClient, model: str, keys: Sequence[str]
) -> dict[str, Sequence[float]]:
    """Embedde en lotes de EMBED_BATCH llamadas. Las claves ya pasan por anonymize."""
    safe = [assert_safe_state(key) for key in keys]
    out: dict[str, Sequence[float]] = {}
    for i in range(0, len(safe), EMBED_BATCH):
        batch = safe[i : i + EMBED_BATCH]
        vectors = client.embed(model=model, texts=batch, purpose="embedding")
        for k, v in zip(batch, vectors, strict=True):
            out[k] = array("f", v)
    return out


def store_embedding(
    conn: sqlite3.Connection, *, key: str, model: str, vector: Sequence[float], updated_at: str
) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO merchant_embeddings (key, model, vector, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET model = excluded.model,
                vector = excluded.vector, updated_at = excluded.updated_at
            """,
            (key, model, _to_blob(vector), updated_at),
        )


def find_similar_labeled(
    conn: sqlite3.Connection,
    vector: Sequence[float],
    *,
    model: str | None = None,
    threshold: float = DEFAULT_THRESHOLD,
) -> tuple[sqlite3.Row, float] | None:
    """Clave más parecida clasificada por user o rule, si supera el umbral."""
    if model is None:
        where = "m.source IN ('user', 'rule')"
        params: tuple = ()
    else:
        where = "m.source IN ('user', 'rule') AND e.model = ?"
        params = (model,)
    rows = conn.execute(
        f"""
        SELECT m.*, e.vector AS vec FROM merchant_embeddings e
        JOIN merchants m ON m.key = e.key
        WHERE {where}
        """,
        params,
    ).fetchall()
    best: tuple[sqlite3.Row, float] | None = None
    for row in rows:
        sim = cosine(vector, _from_blob(row["vec"]))
        if best is None or sim > best[1]:
            best = (row, sim)
    if best is not None and best[1] >= threshold:
        return best
    return None

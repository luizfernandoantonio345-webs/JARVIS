from __future__ import annotations

import hashlib
import logging
import math
import threading
from typing import List

log = logging.getLogger("jarvis.embedding")

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
FALLBACK_DIM = 384


_modelo = None
_trava = threading.Lock()


def modelo():
    """O modelo de embeddings, uma instancia so para memoria, cache e RAG.

    Usa primeiro a copia ja baixada: sem isso a biblioteca consulta o
    HuggingFace a cada carga e, com HTTP 429, fica tentando de novo e trava a
    primeira resposta por dezenas de segundos. So baixa se nao houver copia.
    CPU: a VRAM fica toda para o LLM.
    """
    global _modelo
    if _modelo is None:
        with _trava:
            if _modelo is None:
                from sentence_transformers import SentenceTransformer
                try:
                    _modelo = SentenceTransformer(MODEL_NAME, device="cpu", local_files_only=True)
                except Exception as exc:
                    log.info("[EMBED] sem copia local (%s): baixando %s", type(exc).__name__, MODEL_NAME)
                    _modelo = SentenceTransformer(MODEL_NAME, device="cpu")
    return _modelo


_load_model = modelo  # nome antigo


def _fallback_embedding(text: str) -> List[float]:
    vec = [0.0] * FALLBACK_DIM
    for token in text.lower().split():
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % FALLBACK_DIM
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def get_embedding(text: str) -> List[float]:
    try:
        model = _load_model()
        return [float(v) for v in model.encode(text, normalize_embeddings=True)]
    except Exception:
        return _fallback_embedding(text)


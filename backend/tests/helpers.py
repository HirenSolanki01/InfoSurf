"""Deterministic test helpers shared across backend test modules."""

import hashlib
import math
import re
from typing import Any

_WORD_RE = re.compile(r"[a-z0-9_]+")


class FakeEmbedder:
    """Fast, offline, deterministic bag-of-tokens unit-vector embedder for tests."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim
        self.encode_calls: int = 0

    def get_sentence_embedding_dimension(self) -> int:
        return self.dim

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = _WORD_RE.findall(text.lower())
        if not tokens:
            vec[0] = 1.0
            return vec
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    def encode(
        self,
        sentences: str | list[str],
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        **kwargs: Any,
    ) -> Any:
        _ = (batch_size, normalize_embeddings, kwargs)
        self.encode_calls += 1
        if isinstance(sentences, str):
            return self._embed_one(sentences)
        return [self._embed_one(text) for text in sentences]

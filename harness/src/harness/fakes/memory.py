"""Deterministic offline embedder: hashed bag of words, so equal texts get equal vectors."""

import hashlib
import math


class FakeEmbedder:
    def __init__(self, dims: int = 64) -> None:
        self.dims = dims
        self.calls: list[str] = []

    async def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        values = [0.0] * self.dims
        values[0] = 0.5  # never a zero vector: cosine distance to it is undefined
        for word in text.lower().split():
            digest = hashlib.sha256(word.encode()).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.dims
            values[bucket] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        return [value / norm for value in values]

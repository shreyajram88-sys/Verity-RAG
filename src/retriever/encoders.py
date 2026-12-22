"""The local models: dense embeddings, BM25 term weights and the reranker."""

import re
from pathlib import Path

# bge models expect this prefix on queries, not on passages.
_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def normalise(text: str) -> str:
    """Make figures and fiscal years match however they are written."""
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    return re.sub(r"\bFY\s?'?(\d{4}|\d{2})\b",
                  lambda m: f"fiscal {m[1] if len(m[1]) == 4 else '20' + m[1]}", text)


def _device() -> str:
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


class LocalEncoder:
    def __init__(self, model: str, cache: Path):
        """`cache` keeps the BM25 files; the library's default is Temp, which gets cleaned."""
        from fastembed import SparseTextEmbedding
        from sentence_transformers import SentenceTransformer

        self._dense = SentenceTransformer(model, device=_device())
        self._sparse = SparseTextEmbedding("Qdrant/bm25", cache_dir=str(cache))
        self.size = self._dense.get_embedding_dimension()

    def dense(self, texts: list[str], query: bool = False) -> list[list[float]]:
        if query:
            texts = [_QUERY_PREFIX + t for t in texts]
        return self._dense.encode(texts, normalize_embeddings=True, batch_size=32,
                                  show_progress_bar=False).tolist()

    def sparse(self, texts: list[str], query: bool = False) -> list[tuple[list[int], list[float]]]:
        encode = self._sparse.query_embed if query else self._sparse.embed
        return [(v.indices.tolist(), v.values.tolist())
                for v in encode([normalise(t) for t in texts])]


class LocalReranker:
    def __init__(self, model: str):
        from sentence_transformers import CrossEncoder

        self._model = CrossEncoder(model, device=_device())

    def scores(self, query: str, texts: list[str]) -> list[float]:
        return self._model.predict([(query, t) for t in texts], batch_size=16,
                                   show_progress_bar=False).tolist()

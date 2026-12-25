"""The local models: dense embeddings, BM25 term weights and the reranker."""

import logging
import re
import sys
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

# bge models expect this prefix on queries, not on passages.
_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def normalise(text: str) -> str:
    """Make figures and fiscal years match however they are written."""
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    return re.sub(r"\bFY\s?'?(\d{4}|\d{2})\b",
                  lambda m: f"fiscal {m[1] if len(m[1]) == 4 else '20' + m[1]}", text)


@lru_cache(maxsize=1)
def torch_blocked() -> bool:
    """Whether Windows refuses to load PyTorch, as Smart App Control sometimes does.

    Each refusal takes about half a minute, and other libraries would ask again, so after the
    first one PyTorch counts as not installed until the program is restarted.
    """
    try:
        import torch  # noqa: F401
    except (ImportError, OSError) as error:
        log.warning("searching without PyTorch: %s", error)
        for name in [n for n in sys.modules if n.split(".")[0] == "torch"]:
            del sys.modules[name]
        sys.modules["torch"] = None
        return True
    return False


def _device() -> str:
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


class BackupEncoder:
    """The same embedding model run by ONNX Runtime, for when PyTorch is blocked."""

    def __init__(self, model: str):
        import onnxruntime
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        try:
            weights = hf_hub_download(model, "onnx/model.onnx")
            words = hf_hub_download(model, "tokenizer.json")
        except Exception as error:
            raise RuntimeError(
                "Windows is blocking PyTorch, and the backup search model is not on this computer. "
                "Download it once with:  .\\.venv\\Scripts\\python.exe -c \"from huggingface_hub "
                f"import hf_hub_download as d; d('{model}', 'onnx/model.onnx')\"") from error
        self._words = Tokenizer.from_file(words)
        self._words.enable_truncation(512)
        self._words.enable_padding()
        self._model = onnxruntime.InferenceSession(weights, providers=["CPUExecutionProvider"])
        self._size = self._model.get_outputs()[0].shape[-1]

    def get_embedding_dimension(self) -> int:
        return self._size

    def encode(self, texts: list[str], batch_size: int = 32, **_):
        import numpy as np

        found = np.zeros((len(texts), self._size), dtype=np.float32)
        order = sorted(range(len(texts)), key=lambda n: len(texts[n]))  # similar lengths together
        for start in range(0, len(order), batch_size):
            batch = order[start:start + batch_size]
            read = self._words.encode_batch([texts[n] for n in batch])
            first = self._model.run(None, {
                "input_ids": np.array([r.ids for r in read], dtype=np.int64),
                "attention_mask": np.array([r.attention_mask for r in read], dtype=np.int64),
                "token_type_ids": np.array([r.type_ids for r in read], dtype=np.int64),
            })[0][:, 0]  # bge models describe the whole text in the first token
            found[batch] = first / np.linalg.norm(first, axis=1, keepdims=True)
        return found


class LocalEncoder:
    def __init__(self, model: str, cache: Path):
        """`cache` keeps the BM25 files; the library's default is Temp, which gets cleaned."""
        from fastembed import SparseTextEmbedding

        if torch_blocked():
            self._dense = BackupEncoder(model)
        else:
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

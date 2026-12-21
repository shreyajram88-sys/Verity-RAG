"""The installed stack imports, sees the GPU, and can run a hybrid Qdrant query."""

import importlib

import pytest
from qdrant_client import QdrantClient, models

from scripts.check_env import MODULES


@pytest.mark.parametrize("module", sorted(MODULES.values()))
def test_library_imports(module):
    importlib.import_module(module)


def test_cuda_is_available():
    import torch

    assert torch.cuda.is_available()


def test_embedded_qdrant_hybrid_round_trip(tmp_path):
    """Dense + sparse (IDF) search with RRF, persisted across a reopen."""
    client = QdrantClient(path=str(tmp_path))
    client.create_collection(
        "smoke",
        vectors_config={"dense": models.VectorParams(size=2, distance=models.Distance.COSINE)},
        sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
    )
    client.upsert("smoke", points=[
        models.PointStruct(id=1, payload={"text": "revenue"}, vector={
            "dense": [1.0, 0.0], "bm25": models.SparseVector(indices=[7], values=[1.0])}),
        models.PointStruct(id=2, payload={"text": "board"}, vector={
            "dense": [0.0, 1.0], "bm25": models.SparseVector(indices=[9], values=[1.0])}),
    ])
    client.close()

    client = QdrantClient(path=str(tmp_path))
    result = client.query_points(
        "smoke",
        prefetch=[
            models.Prefetch(query=[1.0, 0.0], using="dense", limit=2),
            models.Prefetch(query=models.SparseVector(indices=[7], values=[1.0]),
                            using="bm25", limit=2),
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=2,
    )
    client.close()

    assert result.points[0].payload["text"] == "revenue"

#!/usr/bin/env python3
"""Unit tests for geneforgelang.ir.fase4.cache_layer (EmbeddingCache / CacheConfig).

These tests exercise the real cache implementation.  The persistent (ChromaDB)
backend is pointed at a temporary directory so that no user state is touched;
every assertion below holds whether or not the optional ChromaDB dependency is
installed, because the in-memory (L1) layer is always used.

NOTE: importing ``geneforgelang.ir.fase4.cache_layer`` normally drags in the
``geneforgelang.ir`` package ``__init__`` (which eagerly imports the external
connectors and may raise at import time).  To keep these unit tests focused on
the cache layer, we first try the normal import and fall back to loading the
module file directly.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
for _p in (_ROOT, _ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import pytest


def _load_cache_layer():
    """Import the cache layer module, tolerating broken sibling packages."""
    try:
        from geneforgelang.ir.fase4 import cache_layer  # type: ignore

        return cache_layer
    except Exception:  # pragma: no cover - depends on sibling package health
        pass

    candidates = [
        _ROOT.parent / "src" / "geneforgelang" / "ir" / "fase4" / "cache_layer.py",
        _ROOT / "src" / "geneforgelang" / "ir" / "fase4" / "cache_layer.py",
        Path.cwd() / "src" / "geneforgelang" / "ir" / "fase4" / "cache_layer.py",
    ]
    for path in candidates:
        if path.is_file():
            spec = importlib.util.spec_from_file_location(
                "gfl_cache_layer_under_test", str(path)
            )
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            return module

    raise ImportError("could not locate cache_layer.py")


_cache_layer = _load_cache_layer()
CacheConfig = _cache_layer.CacheConfig
EmbeddingCache = _cache_layer.EmbeddingCache


# ----------------------------------------------------------------------
# Fixtures / helpers
# ----------------------------------------------------------------------


@pytest.fixture()
def cache(tmp_path) -> EmbeddingCache:
    """An EmbeddingCache whose persistent directory lives in a temp folder."""
    config = CacheConfig(
        db_path=str(tmp_path / "gfl_cache"),
        collection_name="test_embeddings",
    )
    return EmbeddingCache(config)


# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------


def test_cache_config_defaults():
    cfg = CacheConfig()
    assert cfg.db_path == "./gfl_cache"
    assert cfg.collection_name == "embeddings"
    assert cfg.max_entries == 10000
    assert cfg.ttl_seconds is None
    assert cfg.similarity_threshold == 0.95


def test_cache_config_accepts_overrides():
    cfg = CacheConfig(
        db_path="/tmp/other",
        collection_name="custom",
        max_entries=5,
        ttl_seconds=60,
        similarity_threshold=0.5,
    )
    assert cfg.db_path == "/tmp/other"
    assert cfg.collection_name == "custom"
    assert cfg.max_entries == 5
    assert cfg.ttl_seconds == 60
    assert cfg.similarity_threshold == 0.5


def test_cache_falls_back_to_default_config():
    c = EmbeddingCache()
    assert isinstance(c.config, CacheConfig)
    assert c.config.collection_name == "embeddings"


def test_cache_keeps_provided_config(cache):
    assert cache.config.collection_name == "test_embeddings"


# ----------------------------------------------------------------------
# Core put / get
# ----------------------------------------------------------------------


def test_put_returns_true_and_get_roundtrips(cache):
    assert cache.put("k1", {"answer": 42}) is True
    assert cache.get("k1") == {"answer": 42}


def test_get_missing_key_returns_none(cache):
    assert cache.get("does-not-exist") is None


def test_put_overwrites_existing_key(cache):
    cache.put("k", {"v": 1})
    cache.put("k", {"v": 2})
    assert cache.get("k") == {"v": 2}
    assert cache.stats()["memory_entries"] == 1


def test_put_accepts_explicit_embedding(cache):
    vec = [0.25, 0.5, 0.75]
    assert cache.put("k", {"v": 1}, vec) is True
    assert cache.get("k") == {"v": 1}


def test_put_handles_non_json_serializable_value(cache):
    # The memory layer must always accept the value; the persistent layer (if
    # present) degrades gracefully instead of raising.
    value = {"payload": {1, 2, 3}}
    assert cache.put("weird", value) is True
    assert cache.get("weird") is value


# ----------------------------------------------------------------------
# Invalidation / clearing / stats
# ----------------------------------------------------------------------


def test_invalidate_removes_entry(cache):
    cache.put("k", {"v": 1})
    assert cache.get("k") is not None
    assert cache.invalidate("k") is True
    assert cache.get("k") is None


def test_invalidate_missing_key_is_noop(cache):
    assert cache.invalidate("never-stored") is True


def test_clear_empties_memory_cache(cache):
    cache.put("a", {"v": 1})
    cache.put("b", {"v": 2})
    assert cache.stats()["memory_entries"] == 2
    assert cache.clear() is True
    assert cache.stats()["memory_entries"] == 0
    assert cache.get("a") is None


def test_stats_reports_memory_entries_and_db_path(cache):
    cache.put("a", {"v": 1})
    stats = cache.stats()
    assert stats["memory_entries"] == 1
    assert stats["db_path"] == cache.config.db_path


def test_memory_cache_is_per_instance(cache, tmp_path):
    other = EmbeddingCache(CacheConfig(db_path=str(tmp_path / "other_cache")))
    cache.put("shared-key", {"v": 1})
    assert cache.get("shared-key") is not None
    assert other.get("shared-key") is None


# ----------------------------------------------------------------------
# Similarity search
# ----------------------------------------------------------------------


def test_get_similar_returns_list(cache):
    cache.put("a", {"v": 1}, [1.0, 0.0, 0.0])
    result = cache.get_similar([1.0, 0.0, 0.0])
    assert isinstance(result, list)


def test_get_similar_on_empty_cache_returns_empty_list(cache):
    assert cache.get_similar([0.0, 1.0, 0.0]) == []


# ----------------------------------------------------------------------
# Embedding helpers
# ----------------------------------------------------------------------


def test_put_embedding_stores_metadata_and_timestamp(cache):
    vec = [0.1, 0.2, 0.3]
    meta = {"source": "pubmed", "score": 1.5}

    assert cache.put_embedding("TP53", vec, meta) is True

    # put_embedding normalises the key with the entity id upper-cased.
    data = cache.get("emb:TP53")
    assert data is not None
    assert data["entity_id"] == "TP53"
    assert data["embedding"] == vec
    assert data["metadata"] == meta
    assert "timestamp" in data


def test_put_embedding_defaults_metadata_to_empty_dict(cache):
    assert cache.put_embedding("BRCA1", [0.5, 0.5]) is True

    data = cache.get("emb:BRCA1")
    assert data is not None
    assert data["metadata"] == {}
    assert data["embedding"] == [0.5, 0.5]


def test_put_embedding_with_explicit_none_metadata_defaults_to_empty_dict(cache):
    assert cache.put_embedding("EGFR", [0.0, 1.0], None) is True

    data = cache.get("emb:EGFR")
    assert data is not None
    assert data["metadata"] == {}


def test_put_embedding_key_is_case_normalized(cache):
    assert cache.put_embedding("tp53", [0.9, 0.1]) is True

    assert cache.get("emb:TP53") is not None
    assert cache.get("emb:tp53") is None
    assert cache.get_embedding("tp53") == [0.9, 0.1]
    assert cache.get_embedding("TP53") == [0.9, 0.1]


def test_get_embedding_returns_stored_vector(cache):
    vec = [0.2, 0.4, 0.6, 0.8]
    cache.put_embedding("MYC", vec)
    assert cache.get_embedding("MYC") == vec


def test_get_embedding_missing_returns_none(cache):
    assert cache.get_embedding("UNKNOWN_ENTITY") is None


def test_put_embedding_overwrites_previous_entry(cache):
    cache.put_embedding("TP53", [1.0, 0.0], {"round": 1})
    cache.put_embedding("TP53", [0.0, 1.0], {"round": 2})

    data = cache.get("emb:TP53")
    assert data is not None
    assert data["embedding"] == [0.0, 1.0]
    assert data["metadata"] == {"round": 2}
    assert cache.stats()["memory_entries"] == 1


def test_invalidate_removes_embedding_entry(cache):
    cache.put_embedding("TP53", [1.0, 2.0])
    assert cache.get_embedding("TP53") is not None
    assert cache.invalidate("emb:TP53") is True
    assert cache.get_embedding("TP53") is None

# palatium_ai/core/types/__init__.py

"""Shared type helpers and registries."""

from .coerce import coerce_float
from .digest import SHA256_HEX_LENGTH, assert_sha256_hex_match, sha256_hex
from .embeddings import (
    KNOWLEDGE_EMBEDDING_DIM,
    KNOWLEDGE_EMBEDDING_MODEL,
    MEMORY_EMBEDDING_DIM,
    MEMORY_EMBEDDING_MODEL,
    EmbeddingModel,
    assert_vector_dim,
    embedding_dim_for_model,
    embedding_model_for_schema,
)
from .graph_nodes import (
    LEGACY_GRAPH_NODE_IDS,
    NODE_ANALYST,
    NODE_CODER,
    NODE_CONTEXT_ENRICHER_CONTINUATION,
    NODE_CONTEXT_ENRICHER_WEAVING,
    NODE_CRITIC,
    NODE_FORMATTER,
    NODE_INTENT_CLASSIFIER,
    NODE_PARALLEL_WORKERS,
    NODE_QUALITY_REVISION,
    NODE_RESEARCHER,
    NODE_SUPERVISOR,
)
from .model_registry import abstract_tier_for, context_limit_tokens, runtime_tier_for
from .uuid import UUIDv7

__all__ = [
    "KNOWLEDGE_EMBEDDING_DIM",
    "KNOWLEDGE_EMBEDDING_MODEL",
    "LEGACY_GRAPH_NODE_IDS",
    "MEMORY_EMBEDDING_DIM",
    "MEMORY_EMBEDDING_MODEL",
    "NODE_ANALYST",
    "NODE_CODER",
    "NODE_CONTEXT_ENRICHER_CONTINUATION",
    "NODE_CONTEXT_ENRICHER_WEAVING",
    "NODE_CRITIC",
    "NODE_FORMATTER",
    "NODE_INTENT_CLASSIFIER",
    "NODE_PARALLEL_WORKERS",
    "NODE_QUALITY_REVISION",
    "NODE_RESEARCHER",
    "NODE_SUPERVISOR",
    "SHA256_HEX_LENGTH",
    "EmbeddingModel",
    "UUIDv7",
    "abstract_tier_for",
    "assert_sha256_hex_match",
    "assert_vector_dim",
    "coerce_float",
    "context_limit_tokens",
    "embedding_dim_for_model",
    "embedding_model_for_schema",
    "runtime_tier_for",
    "sha256_hex",
]

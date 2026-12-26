"""Backward-compatible facade for collection code generation.

Re-exports CollectionEmitter and CollectionGenerator from collection_emitter.
"""

from .collection_emitter import CollectionEmitter, CollectionGenerator

__all__ = [
    "CollectionEmitter",
    "CollectionGenerator",
]

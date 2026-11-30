"""
ChromaDB-based vector store for Yui's long-term semantic memory.

Stores text chunks with metadata (source, type, importance) and retrieves
them via embedding similarity search.  ChromaDB's built-in all-MiniLM-L6-v2
handles embeddings automatically.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import chromadb

from config.settings import get_settings

logger = logging.getLogger("yui.memory")


# ── Result dataclass ────────────────────────────────────────────
@dataclass
class MemoryResult:
    """Single result from a vector-store query."""
    text: str
    metadata: Dict[str, Any]
    distance: float
    doc_id: str


# ── VectorStore ─────────────────────────────────────────────────
class VectorStore:
    """Persistent ChromaDB vector store backed by ``data/chroma/``."""

    COLLECTION_NAME = "yui_memory"

    def __init__(self) -> None:
        settings = get_settings()
        self._client = chromadb.PersistentClient(path=settings.yui_chroma_path)
        self._collection = self._client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        logger.info(
            "VectorStore initialised – collection '%s' (%d docs)",
            self.COLLECTION_NAME,
            self._collection.count(),
        )

    # ── Public API ──────────────────────────────────────────────

    def add(
        self,
        text: str,
        metadata: Dict[str, Any],
        doc_id: Optional[str] = None,
    ) -> str:
        """Embed *text* and persist it with *metadata*.

        Parameters
        ----------
        text:
            The text chunk to store.
        metadata:
            Must contain at least ``source``, ``timestamp``, ``type``
            (``fact`` | ``episode`` | ``conversation``), and ``importance``
            (1-5).
        doc_id:
            Optional deterministic ID; a UUID-4 is generated if omitted.

        Returns
        -------
        str
            The document ID used for storage.
        """
        doc_id = doc_id or uuid.uuid4().hex

        # Ensure required metadata keys have sensible defaults
        metadata.setdefault("source", "unknown")
        metadata.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
        metadata.setdefault("type", "conversation")
        metadata.setdefault("importance", 3)

        # ChromaDB metadata values must be str | int | float | bool
        sanitised = {k: _sanitise_meta_value(v) for k, v in metadata.items()}

        self._collection.upsert(
            ids=[doc_id],
            documents=[text],
            metadatas=[sanitised],
        )
        logger.debug("Added doc %s (%d chars)", doc_id, len(text))
        return doc_id

    def search(
        self,
        query: str,
        top_k: int = 5,
        where: Optional[Dict[str, Any]] = None,
    ) -> List[MemoryResult]:
        """Return the *top_k* most similar chunks to *query*.

        Parameters
        ----------
        query:
            Natural-language query.
        top_k:
            Maximum number of results.
        where:
            Optional ChromaDB ``where`` filter, e.g.
            ``{"type": "fact"}`` or ``{"importance": {"$gte": 3}}``.
        """
        kwargs: Dict[str, Any] = {
            "query_texts": [query],
            "n_results": min(top_k, self._collection.count() or top_k),
        }
        if where:
            kwargs["where"] = where

        if self._collection.count() == 0:
            return []

        results = self._collection.query(**kwargs)

        out: List[MemoryResult] = []
        for doc, meta, dist, doc_id in zip(
            results["documents"][0],
            results["metadatas"][0],
            results["distances"][0],
            results["ids"][0],
        ):
            out.append(MemoryResult(text=doc, metadata=meta, distance=dist, doc_id=doc_id))
        return out

    def delete(self, doc_id: str) -> None:
        """Remove a document by its ID."""
        self._collection.delete(ids=[doc_id])
        logger.debug("Deleted doc %s", doc_id)

    def count(self) -> int:
        """Return the total number of stored documents."""
        return self._collection.count()


# ── Helpers ─────────────────────────────────────────────────────

def _sanitise_meta_value(value: Any) -> str | int | float | bool:
    """Coerce a metadata value to a ChromaDB-compatible scalar."""
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)

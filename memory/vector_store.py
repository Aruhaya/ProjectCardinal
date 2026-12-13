"""
ChromaDB-based vector store for Yui's long-term semantic memory.

Stores text chunks with rich metadata (category, source, pinned, confidence,
created_at, updated_at) and handles semantic deduplication + same-category
contradiction/supersede hygiene.  ChromaDB's built-in all-MiniLM-L6-v2
handles embeddings automatically.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import chromadb

from config.settings import PROJECT_ROOT, get_settings

logger = logging.getLogger("yui.memory")

MEMORY_CATEGORIES = (
    "identity",
    "project",
    "academic",
    "preference",
    "relationship",
    "schedule",
    "general",
)

MEMORY_SOURCES = (
    "chat",
    "live",
    "manual",
    "transplant",
    "diary",
)

_CATEGORY_ALIASES = {
    "personal": "identity",
    "bio": "identity",
    "profile": "identity",
    "exam": "academic",
    "deadline": "academic",
    "course": "academic",
    "college": "academic",
    "goal": "project",
    "coding": "project",
    "work": "project",
    "pref": "preference",
    "taste": "preference",
    "friend": "relationship",
    "family": "relationship",
    "team": "relationship",
    "event": "schedule",
    "reminder": "schedule",
    "calendar": "schedule",
}

_SOURCE_ALIASES = {
    "auto_memory": "chat",
    "conversation": "chat",
    "explicit_user": "manual",
    "vault": "manual",
    "copilot": "live",
    "import": "transplant",
}

_STOP_WORDS = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "to", "of", "in", "on", "at", "for", "with", "by", "from", "as",
    "and", "or", "but", "not", "that", "this", "it", "he", "she", "they",
    "has", "have", "had", "will", "would", "can", "could", "user", "arghya",
}


def normalize_category(category: Optional[str]) -> str:
    raw = (category or "").strip().lower()
    if raw in MEMORY_CATEGORIES:
        return raw
    if raw in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[raw]
    return "general"


def normalize_source(source: Optional[str]) -> str:
    raw = (source or "").strip().lower()
    if raw in MEMORY_SOURCES:
        return raw
    if raw in _SOURCE_ALIASES:
        return _SOURCE_ALIASES[raw]
    return raw if raw else "chat"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_record(doc_id: str, text: str, meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    m = dict(meta or {})
    ts = str(m.get("updated_at") or m.get("timestamp") or m.get("created_at") or "")
    created = str(m.get("created_at") or m.get("timestamp") or ts or "")
    try:
        conf = float(m.get("confidence", 0.9))
    except (TypeError, ValueError):
        conf = 0.9
    conf = max(0.0, min(1.0, round(conf, 3)))

    raw_cat = m.get("category") or ("general" if m.get("type") != "fact" else "general")
    return {
        "id": doc_id,
        "text": text,
        "category": normalize_category(str(raw_cat)),
        "source": normalize_source(str(m.get("source") or "chat")),
        "pinned": bool(m.get("pinned", False)),
        "created_at": created,
        "updated_at": ts or created,
        "confidence": conf,
        "type": str(m.get("type") or "fact"),
        "importance": int(m.get("importance", 3) or 3),
    }


def _extract_tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if t not in _STOP_WORDS and len(t) > 1]


def _extract_values(text: str) -> set[str]:
    # Capture dates, standalone numbers, ratings, and capitalized non-leading value words
    nums = set(re.findall(r"\b\d[\w:/.-]*\b", (text or "").lower()))
    return nums


def _is_supersede_candidate(old_text: str, new_text: str) -> bool:
    """Detect whether *new_text* is a state/value/status update to *old_text*."""
    old_clean = re.sub(r"\s+", " ", (old_text or "").strip())
    new_clean = re.sub(r"\s+", " ", (new_text or "").strip())
    if not old_clean or not new_clean or old_clean.lower() == new_clean.lower():
        return False

    old_tokens = set(_extract_tokens(old_clean))
    new_tokens = set(_extract_tokens(new_clean))
    shared = old_tokens & new_tokens
    differing = old_tokens ^ new_tokens

    # Same subject/metric with updated numbers/dates (e.g., deadline moved or rating changed)
    old_vals = _extract_values(old_clean)
    new_vals = _extract_values(new_clean)
    if old_vals != new_vals and len(shared) >= 2:
        return True

    # Shared multi-token subject + different status/predicate/value (or explicit update phrasing)
    update_cues = (
        "now", "updated", "rescheduled", "postponed", "moved", "changed", "switched",
        "no longer", "finished", "completed", "cancelled", "dropped", "instead", "current",
    )
    has_cue = any(cue in new_clean.lower() for cue in update_cues)
    if len(shared) >= 3 and len(differing) >= 1:
        return True
    if has_cue and len(shared) >= 2 and len(differing) >= 1:
        return True

    return False


# ── Result dataclass ────────────────────────────────────────────
@dataclass
class MemoryResult:
    """Single result from a vector-store query."""
    text: str
    metadata: Dict[str, Any]
    distance: float
    doc_id: str


# ── VectorStore / VectorMemoryStore ─────────────────────────────
class VectorStore:
    """Persistent ChromaDB vector store backed by ``data/chroma/``."""

    COLLECTION_NAME = "yui_memory"

    def __init__(self, path: str | None = None) -> None:
        settings = get_settings()
        db_path = path or settings.yui_chroma_path
        self._client = chromadb.PersistentClient(path=db_path)
        self._collection = self._client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        logger.info(
            "VectorStore initialised – collection '%s' (%d docs)",
            self.COLLECTION_NAME,
            self._collection.count(),
        )

    # ── Core CRUD ───────────────────────────────────────────────

    def add(
        self,
        text: str,
        metadata: Dict[str, Any],
        doc_id: Optional[str] = None,
    ) -> str:
        """Embed *text* and persist it with backward-compatible *metadata*."""
        doc_id = doc_id or uuid.uuid4().hex
        now = _now_iso()

        meta = dict(metadata or {})
        meta["source"] = normalize_source(str(meta.get("source") or "chat"))
        meta["category"] = normalize_category(str(meta.get("category") or "general"))
        meta["pinned"] = bool(meta.get("pinned", False))
        try:
            meta["confidence"] = max(0.0, min(1.0, float(meta.get("confidence", 0.9))))
        except (TypeError, ValueError):
            meta["confidence"] = 0.9
        meta.setdefault("created_at", now)
        meta.setdefault("updated_at", now)
        meta.setdefault("timestamp", meta["updated_at"])
        meta.setdefault("type", "conversation")
        meta.setdefault("importance", 5 if meta["pinned"] else 3)

        sanitised = {k: _sanitise_meta_value(v) for k, v in meta.items()}

        self._collection.upsert(
            ids=[doc_id],
            documents=[text],
            metadatas=[sanitised],
        )
        logger.debug("Upserted doc %s (%d chars)", doc_id, len(text))
        return doc_id

    def search(
        self,
        query: str,
        top_k: int = 5,
        where: Optional[Dict[str, Any]] = None,
    ) -> List[MemoryResult]:
        """Return the *top_k* most similar chunks to *query*."""
        count = self._collection.count()
        if count == 0:
            return []

        kwargs: Dict[str, Any] = {
            "query_texts": [query],
            "n_results": min(top_k, count),
        }
        if where:
            kwargs["where"] = where

        results = self._collection.query(**kwargs)
        docs = (results.get("documents") or [[]])[0]
        metas = (results.get("metadatas") or [[]])[0]
        dists = (results.get("distances") or [[]])[0]
        ids = (results.get("ids") or [[]])[0]

        out: List[MemoryResult] = []
        for doc, meta, dist, doc_id in zip(docs, metas, dists, ids):
            out.append(MemoryResult(text=doc, metadata=meta or {}, distance=dist, doc_id=doc_id))
        return out

    def delete(self, doc_id: str) -> None:
        """Remove a document by its ID."""
        self._collection.delete(ids=[doc_id])
        logger.debug("Deleted doc %s", doc_id)

    def delete_memory(self, memory_id: str) -> bool:
        """Remove a memory item by ID; return True if it existed."""
        if self._collection.count() == 0:
            return False
        existing = self._collection.get(ids=[memory_id])
        if not existing or not existing.get("ids"):
            return False
        self._collection.delete(ids=[memory_id])
        logger.info("Deleted memory %s", memory_id)
        return True

    def count(self) -> int:
        """Return the total number of stored documents."""
        return self._collection.count()

    def list_memories(
        self,
        category: Optional[str] = None,
        search: str = "",
        pinned_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """List/filter/search stored memories cleanly with category counts and pagination."""
        if self._collection.count() == 0:
            return {
                "items": [],
                "total": 0,
                "total_all": 0,
                "pinned_count": 0,
                "categories": {cat: 0 for cat in MEMORY_CATEGORIES},
            }

        raw = self._collection.get(include=["documents", "metadatas"])
        ids = raw.get("ids") or []
        docs = raw.get("documents") or []
        metas = raw.get("metadatas") or []

        all_items: list[dict[str, Any]] = []
        cat_counts: dict[str, int] = {cat: 0 for cat in MEMORY_CATEGORIES}
        pinned_count = 0

        for doc_id, doc, meta in zip(ids, docs, metas):
            item = _normalize_record(doc_id, str(doc or ""), meta)
            all_items.append(item)
            cat_counts[item["category"]] = cat_counts.get(item["category"], 0) + 1
            if item["pinned"]:
                pinned_count += 1

        norm_filter_cat = normalize_category(category) if category and category.lower() != "all" else None
        q_low = (search or "").strip().lower()

        filtered = []
        for item in all_items:
            if pinned_only and not item["pinned"]:
                continue
            if norm_filter_cat and item["category"] != norm_filter_cat:
                continue
            if q_low:
                hay = f"{item['text']} {item['category']} {item['source']}".lower()
                if q_low not in hay:
                    continue
            filtered.append(item)

        # Pinned first, then newest updated_at descending
        filtered.sort(key=lambda it: (1 if it["pinned"] else 0, it["updated_at"]), reverse=True)

        safe_offset = max(0, int(offset or 0))
        safe_limit = max(1, min(500, int(limit or 100)))
        page_items = filtered[safe_offset : safe_offset + safe_limit]

        return {
            "items": page_items,
            "total": len(filtered),
            "total_all": len(all_items),
            "pinned_count": pinned_count,
            "categories": cat_counts,
        }

    def update_memory(
        self,
        memory_id: str,
        text: Optional[str] = None,
        category: Optional[str] = None,
        pinned: Optional[bool] = None,
        confidence: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Update text (re-embedding via upsert), category, pinned flag, or confidence."""
        if self._collection.count() == 0:
            return None
        existing = self._collection.get(ids=[memory_id], include=["documents", "metadatas"])
        if not existing or not existing.get("ids"):
            return None

        old_doc = str((existing.get("documents") or [""])[0] or "")
        old_meta = dict((existing.get("metadatas") or [{}])[0] or {})

        new_text = (text if text is not None else old_doc).strip()
        if not new_text:
            raise ValueError("Memory text cannot be empty.")

        now = _now_iso()
        old_meta.setdefault("created_at", old_meta.get("timestamp") or now)
        old_meta.setdefault("source", "chat")
        old_meta.setdefault("type", "fact")

        if category is not None:
            old_meta["category"] = normalize_category(category)
        else:
            old_meta["category"] = normalize_category(str(old_meta.get("category") or "general"))

        if pinned is not None:
            old_meta["pinned"] = bool(pinned)
            old_meta["importance"] = 5 if pinned else max(3, int(old_meta.get("importance", 3) or 3))
        else:
            old_meta["pinned"] = bool(old_meta.get("pinned", False))

        if confidence is not None:
            old_meta["confidence"] = max(0.0, min(1.0, float(confidence)))
        else:
            old_meta.setdefault("confidence", 0.9)

        old_meta["source"] = normalize_source(str(old_meta.get("source") or "chat"))
        old_meta["updated_at"] = now
        old_meta["timestamp"] = now

        sanitised = {k: _sanitise_meta_value(v) for k, v in old_meta.items()}
        self._collection.upsert(
            ids=[memory_id],
            documents=[new_text],
            metadatas=[sanitised],
        )
        return _normalize_record(memory_id, new_text, sanitised)

    def get_pinned_memories(self, limit: int = 12) -> List[Dict[str, Any]]:
        """Return all pinned facts sorted by updated_at descending."""
        if self._collection.count() == 0:
            return []
        try:
            raw = self._collection.get(where={"pinned": True}, include=["documents", "metadatas"])
            ids = raw.get("ids") or []
            docs = raw.get("documents") or []
            metas = raw.get("metadatas") or []
            items = [_normalize_record(i, str(d or ""), m) for i, d, m in zip(ids, docs, metas)]
        except Exception:
            items = self.list_memories(pinned_only=True, limit=max(limit, 50))["items"]

        items.sort(key=lambda it: it["updated_at"], reverse=True)
        return items[: max(1, int(limit or 12))]

    def is_near_duplicate(self, text: str, threshold: float = 0.88) -> bool:
        """Return True if an existing vector has cosine similarity >= threshold."""
        if self._collection.count() == 0:
            return False
        matches = self.search(text, top_k=1)
        if not matches:
            return False
        similarity = 1.0 - float(matches[0].distance)
        return similarity >= threshold

    def upsert_with_hygiene(
        self,
        fact_text: str,
        category: str = "general",
        source: str = "chat",
        pinned: bool = False,
        confidence: float = 0.9,
        sim_dedup: float = 0.88,
        sim_supersede: float = 0.76,
    ) -> Dict[str, Any]:
        """Insert a fact cleanly with duplicate skipping & same-category supersede replacement."""
        cleaned = re.sub(r"\s+", " ", (fact_text or "").strip())
        if not cleaned:
            return {"action": "empty", "stored": False, "updated": False, "reason": "empty", "fact": ""}

        norm_cat = normalize_category(category)
        norm_src = normalize_source(source)
        now = _now_iso()

        if self._collection.count() > 0:
            matches = self.search(cleaned, top_k=3)
            for m in matches:
                similarity = 1.0 - float(m.distance)
                m_norm_cat = normalize_category(str((m.metadata or {}).get("category") or "general"))

                if similarity >= sim_dedup:
                    # Bump updated_at (and pin if newly requested) without duplicating
                    was_pinned = bool((m.metadata or {}).get("pinned", False))
                    self.update_memory(
                        m.doc_id,
                        pinned=(was_pinned or bool(pinned)),
                    )
                    logger.debug("Skipped duplicate memory fact (sim=%.3f): %s", similarity, cleaned)
                    return {
                        "action": "skipped_duplicate",
                        "stored": False,
                        "updated": False,
                        "reason": "duplicate",
                        "doc_id": m.doc_id,
                        "fact": m.text,
                        "category": m_norm_cat,
                        "similarity": round(similarity, 4),
                    }

                if sim_supersede <= similarity < sim_dedup and m_norm_cat == norm_cat:
                    if _is_supersede_candidate(m.text, cleaned):
                        was_pinned = bool((m.metadata or {}).get("pinned", False))
                        updated_rec = self.update_memory(
                            m.doc_id,
                            text=cleaned,
                            category=norm_cat,
                            pinned=(was_pinned or bool(pinned)),
                            confidence=confidence,
                        )
                        logger.info(
                            "Superseded stale memory [%s -> %s] (sim=%.3f): %r -> %r",
                            m.doc_id,
                            norm_cat,
                            similarity,
                            m.text,
                            cleaned,
                        )
                        return {
                            "action": "updated",
                            "stored": False,
                            "updated": True,
                            "reason": "superseded",
                            "superseded_id": m.doc_id,
                            "previous_text": m.text,
                            "doc_id": m.doc_id,
                            "fact": (updated_rec or {}).get("text", cleaned),
                            "category": norm_cat,
                            "similarity": round(similarity, 4),
                        }

        doc_id = self.add(
            text=cleaned,
            metadata={
                "type": "fact",
                "category": norm_cat,
                "source": norm_src,
                "pinned": bool(pinned),
                "confidence": confidence,
                "created_at": now,
                "updated_at": now,
                "timestamp": now,
                "importance": 5 if pinned else 4,
            },
        )
        logger.info("Stored novel long-term memory [%s/%s]: %s", norm_cat, norm_src, cleaned)
        return {
            "action": "added",
            "stored": True,
            "updated": False,
            "doc_id": doc_id,
            "fact": cleaned,
            "category": norm_cat,
        }

    def add_fact_if_novel(
        self,
        fact: str,
        category: str = "general",
        source: str = "chat",
        importance: int = 4,
        threshold: float = 0.88,
        pinned: bool = False,
    ) -> Dict[str, Any]:
        """Store an atomic fact via hygiene upsert (preserving legacy callers)."""
        res = self.upsert_with_hygiene(
            fact_text=fact,
            category=category,
            source=source,
            pinned=pinned or (importance >= 5),
            sim_dedup=threshold,
        )
        return res

    def export_backup(self, backup_dir: Optional[Path] = None) -> Dict[str, Any]:
        """Export a timestamped JSON snapshot of all stored ChromaDB memories."""
        target_dir = Path(backup_dir) if backup_dir is not None else (PROJECT_ROOT / "data" / "backups")
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = target_dir / f"memories_{stamp}.json"
        if out_path.exists():
            out_path = target_dir / f"memories_{stamp}_{uuid.uuid4().hex[:6]}.json"

        snapshot = self.list_memories(limit=10000, offset=0)
        exported_at = _now_iso()
        payload = {
            "exported_at": exported_at,
            "count": snapshot["total_all"],
            "pinned_count": snapshot["pinned_count"],
            "categories": snapshot["categories"],
            "memories": snapshot["items"],
        }
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        logger.info("Exported ChromaDB memory backup (%d items) -> %s", snapshot["total_all"], out_path)
        return {
            "path": str(out_path),
            "filename": out_path.name,
            "count": snapshot["total_all"],
            "exported_at": exported_at,
        }


# Requested alias for Task 1 compatibility
VectorMemoryStore = VectorStore


# ── Helpers ─────────────────────────────────────────────────────

def _sanitise_meta_value(value: Any) -> str | int | float | bool:
    """Coerce a metadata value to a ChromaDB-compatible scalar."""
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)

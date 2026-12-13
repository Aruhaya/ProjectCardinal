"""Phase 3: Persistent ChromaDB memory & chat history ingestion tests."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import chromadb
import pytest

from memory.chat_store import ChatStore
from memory.retriever import MemoryRetriever
from memory.summarizer import Summarizer
from memory.vector_store import VectorStore
from scripts.ingest_history import (
    _chunk_text,
    _content_hash,
    _parse_html,
    _parse_json,
    _parse_txt,
)


def test_memory_ingestion_dedup_facts_and_retrieval(tmp_path):
    # Isolated SQLite + ChromaDB test storage
    chat_db = tmp_path / "test_chat.db"
    chroma_dir = tmp_path / "test_chroma"
    chat_store = ChatStore(db_path=chat_db)

    # Create VectorStore using a temporary collection name
    vs = VectorStore(path=str(chroma_dir))
    # Replace collection with a unique temporary collection so we never pollute yui_memory
    temp_col_name = f"test_mem_{uuid.uuid4().hex[:8]}"
    vs._collection = vs._client.get_or_create_collection(
        name=temp_col_name,
        metadata={"hnsw:space": "cosine"},
    )

    try:
        # 1. Synthetic JSON export (ChatGPT-style list)
        json_file = tmp_path / "export.json"
        json_file.write_text(
            json.dumps([
                {"role": "user", "content": "My name is Arghya and I love building local AI assistants."},
                {"role": "assistant", "content": "Got it, Arghya! Local AI is awesome."},
                # Duplicate message to test hash deduplication
                {"role": "user", "content": "My name is Arghya and I love building local AI assistants."},
            ]),
            encoding="utf-8",
        )

        # 2. Synthetic TXT export
        txt_file = tmp_path / "export.txt"
        txt_file.write_text(
            "User: I live in Bengaluru and I use an RTX 5060 laptop.\n"
            "Assistant: Nice, 8GB VRAM is great for 4B-8B quantized models.\n",
            encoding="utf-8",
        )

        # 3. Synthetic HTML export
        html_file = tmp_path / "export.html"
        html_file.write_text(
            "<html><body><p>I work on Project Yui every evening.</p></body></html>",
            encoding="utf-8",
        )

        parsed = _parse_json(json_file) + _parse_txt(txt_file) + _parse_html(html_file)
        assert len(parsed) >= 5

        summarizer = Summarizer()
        seen_hashes: set[str] = set()
        stored_chunks = 0

        for msg in parsed:
            h = _content_hash(msg["content"])
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            chat_store.save_message("ingest_test", msg["role"], msg["content"])
            for chunk in _chunk_text(msg["content"]):
                vs.add(
                    text=chunk,
                    metadata={"source": "test_ingest", "type": "conversation", "importance": 3},
                )
                stored_chunks += 1

        # Duplicate was rejected
        assert len(seen_hashes) == len(parsed) - 1
        assert vs.count() == stored_chunks

        # Biographical fact extraction
        all_msgs = chat_store.get_session_messages("ingest_test", limit=50)
        facts = summarizer.extract_facts(all_msgs)
        assert len(facts) >= 2
        for f in facts:
            chat_store.save_fact(f, source="test_ingest")

        # Semantic retrieval accuracy
        retriever = MemoryRetriever(vector_store=vs, chat_store=chat_store)
        sem = retriever.get_semantic_memory("What GPU does the user have?")
        assert "5060" in sem or "RTX" in sem

        facts_text = retriever.get_user_facts()
        assert "Arghya" in facts_text or "Bengaluru" in facts_text
    finally:
        vs._client.delete_collection(temp_col_name)

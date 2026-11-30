"""
CLI tool to ingest exported chat histories into Yui's memory stores.

Supported formats
-----------------
* **json**  — ChatGPT / Claude JSON exports (array of message objects).
* **txt**   — Plain-text transcripts (``User: …`` / ``Assistant: …``).
* **html**  — HTML exports (strips tags, then parses like txt).
* **xml**   — Simple ``<message role="…">content</message>`` XML files.
* **auto**  — Detect format from file extension / content sniffing.

Usage::

    python -m scripts.ingest_history --file export.json --format json
    python -m scripts.ingest_history --file chat.txt --format auto
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yui.memory")

# ── Lazy heavy imports (keep startup fast for --help) ───────────
_rich_available: Optional[bool] = None


def _has_rich() -> bool:
    global _rich_available
    if _rich_available is None:
        try:
            import rich  # noqa: F401
            _rich_available = True
        except ImportError:
            _rich_available = False
    return _rich_available


# ── Constants ───────────────────────────────────────────────────
CHUNK_SIZE = 500          # max chars per chunk
CHUNK_OVERLAP = 50        # overlap between consecutive chunks


# ════════════════════════════════════════════════════════════════
#  Format parsers
# ════════════════════════════════════════════════════════════════

def _parse_json(path: Path) -> List[Dict[str, Any]]:
    """Parse ChatGPT / Claude style JSON exports.

    Expects either:
    - A flat list of ``{"role": ..., "content": ...}`` dicts, or
    - A nested structure with a ``mapping`` key (ChatGPT full export).
    """
    data = json.loads(path.read_text(encoding="utf-8"))

    # Flat list of messages
    if isinstance(data, list):
        return _normalise_messages(data)

    # ChatGPT full export (list of conversations)
    if isinstance(data, list) and data and "mapping" in data[0]:
        messages: List[Dict[str, Any]] = []
        for convo in data:
            for node in convo.get("mapping", {}).values():
                msg = node.get("message")
                if msg and msg.get("content", {}).get("parts"):
                    messages.append({
                        "role": msg["author"]["role"],
                        "content": " ".join(msg["content"]["parts"]),
                    })
        return _normalise_messages(messages)

    # Single conversation object with messages key
    if isinstance(data, dict) and "messages" in data:
        return _normalise_messages(data["messages"])

    # Single conversation object with mapping key
    if isinstance(data, dict) and "mapping" in data:
        messages = []
        for node in data["mapping"].values():
            msg = node.get("message")
            if msg and msg.get("content", {}).get("parts"):
                messages.append({
                    "role": msg["author"]["role"],
                    "content": " ".join(msg["content"]["parts"]),
                })
        return _normalise_messages(messages)

    raise ValueError("Unrecognised JSON structure — expected a list of messages or ChatGPT export format.")


def _parse_txt(path: Path) -> List[Dict[str, Any]]:
    """Parse plain-text transcripts with ``Role: content`` lines."""
    text = path.read_text(encoding="utf-8")
    messages: List[Dict[str, Any]] = []
    current_role: Optional[str] = None
    current_lines: List[str] = []

    role_re = re.compile(r"^(user|assistant|human|ai|system)\s*:\s*", re.I)

    for line in text.splitlines():
        m = role_re.match(line)
        if m:
            if current_role is not None:
                messages.append({
                    "role": _map_role(current_role),
                    "content": "\n".join(current_lines).strip(),
                })
            current_role = m.group(1)
            current_lines = [line[m.end():]]
        else:
            current_lines.append(line)

    if current_role and current_lines:
        messages.append({
            "role": _map_role(current_role),
            "content": "\n".join(current_lines).strip(),
        })

    return [m for m in messages if m["content"]]


class _HTMLStripper(HTMLParser):
    """Minimal HTML→text converter."""

    def __init__(self) -> None:
        super().__init__()
        self._parts: List[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


def _parse_html(path: Path) -> List[Dict[str, Any]]:
    """Strip HTML tags, then parse as plain text."""
    raw = path.read_text(encoding="utf-8")
    stripper = _HTMLStripper()
    stripper.feed(raw)
    text = stripper.get_text()

    # Write stripped text to a temp StringIO and parse as txt
    tmp = Path(path).with_suffix(".tmp.txt")
    tmp.write_text(text, encoding="utf-8")
    try:
        return _parse_txt(tmp)
    finally:
        tmp.unlink(missing_ok=True)


def _parse_xml(path: Path) -> List[Dict[str, Any]]:
    """Parse ``<message role="…">content</message>`` XML files."""
    tree = ET.parse(path)
    root = tree.getroot()
    messages: List[Dict[str, Any]] = []
    for elem in root.iter("message"):
        role = elem.attrib.get("role", "user")
        content = (elem.text or "").strip()
        if content:
            messages.append({"role": _map_role(role), "content": content})
    return messages


_FORMAT_PARSERS = {
    "json": _parse_json,
    "txt": _parse_txt,
    "html": _parse_html,
    "xml": _parse_xml,
}


def _detect_format(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    if ext in _FORMAT_PARSERS:
        return ext
    # Sniff first bytes
    head = path.read_bytes(1024) if path.stat().st_size > 0 else b""
    if head.lstrip().startswith(b"{") or head.lstrip().startswith(b"["):
        return "json"
    if head.lstrip().startswith(b"<"):
        if b"<message" in head:
            return "xml"
        return "html"
    return "txt"


# ════════════════════════════════════════════════════════════════
#  Normalisation & chunking
# ════════════════════════════════════════════════════════════════

def _map_role(role: str) -> str:
    return {"human": "user", "ai": "assistant"}.get(role.lower(), role.lower())


def _normalise_messages(raw: List[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = item.get("role", item.get("author", {}).get("role", ""))
        content = item.get("content", "")
        if isinstance(content, dict):
            parts = content.get("parts", [])
            content = " ".join(str(p) for p in parts if isinstance(p, str))
        if isinstance(content, list):
            content = " ".join(str(p) for p in content if isinstance(p, str))
        content = str(content).strip()
        if role and content:
            out.append({"role": _map_role(role), "content": content})
    return out


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _chunk_text(text: str, max_len: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> List[str]:
    """Split *text* into overlapping chunks."""
    if len(text) <= max_len:
        return [text]
    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = start + max_len
        chunks.append(text[start:end])
        start = end - overlap
    return chunks


# ════════════════════════════════════════════════════════════════
#  Main ingestion pipeline
# ════════════════════════════════════════════════════════════════

def ingest(
    file_path: str | Path,
    fmt: str = "auto",
    session_id: str | None = None,
    source_label: str | None = None,
) -> Dict[str, int]:
    """Run the full ingestion pipeline and return stats.

    Returns dict with keys: ``messages``, ``chunks``, ``facts``, ``skipped``.
    """
    # Import heavy deps here so the module stays importable cheaply
    from memory.chat_store import ChatStore
    from memory.summarizer import Summarizer
    from memory.vector_store import VectorStore

    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    if fmt == "auto":
        fmt = _detect_format(path)
        logger.info("Auto-detected format: %s", fmt)

    parser = _FORMAT_PARSERS.get(fmt)
    if parser is None:
        raise ValueError(f"Unknown format: {fmt!r}. Choose from {list(_FORMAT_PARSERS)}")

    messages = parser(path)
    logger.info("Parsed %d messages from %s", len(messages), path.name)

    session_id = session_id or uuid.uuid4().hex
    source = source_label or path.name

    vs = VectorStore()
    cs = ChatStore()
    summarizer = Summarizer()

    seen_hashes: set[str] = set()
    stats = {"messages": 0, "chunks": 0, "facts": 0, "skipped": 0}

    # Optional Rich progress bar
    progress_ctx = _make_progress(len(messages))

    with progress_ctx as update:
        for msg in messages:
            content = msg["content"]
            h = _content_hash(content)
            if h in seen_hashes:
                stats["skipped"] += 1
                update(1)
                continue
            seen_hashes.add(h)

            # Save to ChatStore
            cs.save_message(session_id, msg["role"], content)
            stats["messages"] += 1

            # Chunk and embed into VectorStore
            chunks = _chunk_text(content)
            for chunk in chunks:
                doc_id = _content_hash(chunk)
                vs.add(
                    text=chunk,
                    metadata={
                        "source": source,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "type": "conversation",
                        "importance": 2,
                        "role": msg["role"],
                        "session_id": session_id,
                    },
                    doc_id=doc_id,
                )
                stats["chunks"] += 1

            update(1)

    # Extract & store facts
    facts = summarizer.extract_facts(messages)
    for fact in facts:
        cs.save_fact(fact, source=source, confidence=0.9)
        vs.add(
            text=fact,
            metadata={
                "source": source,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "type": "fact",
                "importance": 4,
            },
        )
        stats["facts"] += 1

    logger.info(
        "Ingestion complete — %d msgs, %d chunks, %d facts, %d skipped",
        stats["messages"], stats["chunks"], stats["facts"], stats["skipped"],
    )
    return stats


# ── Progress bar helper ─────────────────────────────────────────

class _NullProgress:
    """No-op context manager when Rich is unavailable."""
    def __enter__(self):
        return lambda _advance: None
    def __exit__(self, *_):
        pass


def _make_progress(total: int):
    if _has_rich():
        from rich.progress import Progress, BarColumn, TextColumn, TimeRemainingColumn

        class _RichProgress:
            def __init__(self):
                self._progress = Progress(
                    TextColumn("[bold blue]Ingesting"),
                    BarColumn(),
                    TextColumn("{task.completed}/{task.total}"),
                    TimeRemainingColumn(),
                )
                self._task = None

            def __enter__(self):
                self._progress.__enter__()
                self._task = self._progress.add_task("ingest", total=total)
                def advance(n: int = 1):
                    self._progress.update(self._task, advance=n)
                return advance

            def __exit__(self, *exc):
                return self._progress.__exit__(*exc)

        return _RichProgress()

    return _NullProgress()


# ════════════════════════════════════════════════════════════════
#  CLI entry-point
# ════════════════════════════════════════════════════════════════

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest chat history exports into Yui's memory stores.",
    )
    parser.add_argument("--file", "-f", required=True, help="Path to the export file.")
    parser.add_argument(
        "--format",
        choices=["json", "txt", "html", "xml", "auto"],
        default="auto",
        help="Export format (default: auto-detect).",
    )
    parser.add_argument("--session-id", default=None, help="Override session ID.")
    parser.add_argument("--source", default=None, help="Label for the data source.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")

    stats = ingest(args.file, fmt=args.format, session_id=args.session_id, source_label=args.source)
    print(f"\n✓ Done — {stats['messages']} messages, {stats['chunks']} chunks, "
          f"{stats['facts']} facts extracted, {stats['skipped']} duplicates skipped.")


if __name__ == "__main__":
    main()

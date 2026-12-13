"""
Bulk Memory Transplant Pipeline for Project Yui.

Parses external chat exports and note archives (.json, .xml, .html, .txt, .md),
chunks conversations with overlap, extracts durable atomic facts using either
local Ollama (num_ctx=8192) or paced Gemini 3.5 Flash Lite (>=4.5s/batch),
creates a pre-import ChromaDB JSON backup, and merges facts via contradiction
hygiene + cosine deduplication.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from config.settings import PROJECT_ROOT, get_settings
from memory.vector_store import MEMORY_CATEGORIES, VectorStore, normalize_category

logger = logging.getLogger("yui.transplant")

_CLOUD_MIN_DELAY_S = 4.5
_DEFAULT_CHUNK_CHARS = 2500
_DEFAULT_OVERLAP_CHARS = 250

_JOBS: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Format Parsers ──────────────────────────────────────────────

class _CleanHTMLTextParser(HTMLParser):
    """Extract clean readable conversation text from HTML / Google Takeout exports."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header"}
    _BLOCK_TAGS = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "article", "section", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and low in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and low in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        return _clean_transcript_text(raw)


def _clean_transcript_text(text: str) -> str:
    """Normalize whitespace and strip standalone timestamp/divider noise."""
    normalized = html.unescape(text or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned_lines: list[str] = []
    for raw_line in normalized.splitlines():
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not line:
            continue
        # Drop standalone divider lines like '---' or '===='
        if re.fullmatch(r"[-_=*]{3,}", line):
            continue
        # Strip noisy leading WhatsApp/chat export timestamps when followed by content
        line = re.sub(r"^\[?\d{1,4}[/-]\d{1,2}[/-]\d{1,4}(?:,?\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)?\]?\s*[-–]?\s*", "", line)
        # Drop pure standalone timestamps
        if re.fullmatch(r"(?:\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?|\d{1,2}:\d{2}(?:\s*[AP]M)?)", line, flags=re.I):
            continue
        if line:
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines)


def _extract_json_messages(data: Any) -> list[str]:
    """Extract readable turns/notes from ChatGPT, Gemini Takeout, Claude, or generic JSON."""
    lines: list[str] = []

    def _parts_to_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, dict):
            if isinstance(content.get("parts"), list):
                return " ".join(str(p) for p in content["parts"] if isinstance(p, (str, int, float)))
            for k in ("text", "content", "value", "body"):
                if k in content and isinstance(content[k], str):
                    return content[k]
        if isinstance(content, list):
            chunks = []
            for item in content:
                if isinstance(item, str):
                    chunks.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    chunks.append(item["text"])
            return " ".join(chunks)
        return ""

    def _walk(node: Any, conv_title: str = "") -> None:
        if isinstance(node, list):
            for el in node:
                _walk(el, conv_title)
            return
        if not isinstance(node, dict):
            return

        title = str(node.get("title") or conv_title or "").strip()

        # ChatGPT export format: mapping dict of message nodes
        if isinstance(node.get("mapping"), dict):
            if title:
                lines.append(f"[Topic: {title}]")
            nodes = list(node["mapping"].values())
            # Sort best-effort by create_time if present
            nodes.sort(
                key=lambda n: float(((n.get("message") or {}).get("create_time") or 0) if isinstance(n, dict) else 0)
            )
            for item in nodes:
                msg = item.get("message") if isinstance(item, dict) else None
                if not isinstance(msg, dict):
                    continue
                role = str(((msg.get("author") or {}).get("role") or "user")).strip().lower()
                if role == "system":
                    continue
                txt = _parts_to_text(msg.get("content")).strip()
                if txt:
                    lines.append(f"{role.capitalize()}: {txt}")
            return

        # Standard list of turns: messages / turns / conversation / history / items
        for key in ("messages", "turns", "conversation", "history", "chat_history", "entries"):
            if isinstance(node.get(key), list):
                if title:
                    lines.append(f"[Topic: {title}]")
                for m in node[key]:
                    _walk(m, title)
                return

        # Single message dict
        if any(k in node for k in ("content", "text", "parts", "message", "body", "prompt", "response", "fact")):
            if "prompt" in node or "response" in node:
                if node.get("prompt"):
                    lines.append(f"User: {str(node['prompt']).strip()}")
                if node.get("response"):
                    lines.append(f"Assistant: {str(node['response']).strip()}")
                return
            role = str(node.get("role") or node.get("author") or node.get("sender") or "").strip()
            txt = ""
            for k in ("content", "text", "message", "body", "fact", "parts"):
                if k in node and node[k] is not None:
                    txt = _parts_to_text(node[k]).strip()
                    if txt:
                        break
            if txt and role.lower() != "system":
                lines.append(f"{role.capitalize()}: {txt}" if role else txt)
            return

        # Wrapper dict (e.g., {"conversations": [...]})
        for val in node.values():
            if isinstance(val, (list, dict)):
                _walk(val, title)

    _walk(data)
    return [line for line in lines if line.strip()]


def parse_export_content(raw_bytes: bytes | str, filename: str = "export.txt") -> str:
    """Parse .json, .xml, .html/.htm, .txt, or .md into clean conversation/note text."""
    text_data = (
        raw_bytes.decode("utf-8", errors="replace")
        if isinstance(raw_bytes, (bytes, bytearray))
        else str(raw_bytes or "")
    )
    ext = Path(filename or "export.txt").suffix.lower()

    if ext == ".json":
        parsed = json.loads(text_data)
        extracted = _extract_json_messages(parsed)
        return _clean_transcript_text("\n".join(extracted) if extracted else text_data)

    if ext in {".html", ".htm"}:
        parser = _CleanHTMLTextParser()
        parser.feed(text_data)
        parser.close()
        return parser.get_text()

    if ext == ".xml":
        try:
            root = ET.fromstring(text_data)
            xml_lines: list[str] = []
            msg_tags = {"message", "msg", "turn", "entry", "item", "note", "utterance", "post"}
            found_structured = False
            for el in root.iter():
                tag_clean = el.tag.split("}")[-1].lower()
                if tag_clean in msg_tags:
                    found_structured = True
                    speaker = (
                        el.attrib.get("role")
                        or el.attrib.get("sender")
                        or el.attrib.get("author")
                        or el.findtext("author")
                        or el.findtext("sender")
                        or el.findtext("role")
                        or ""
                    ).strip()
                    body = (el.findtext("text") or el.findtext("content") or el.findtext("body") or "".join(el.itertext())).strip()
                    if body:
                        xml_lines.append(f"{speaker.capitalize()}: {body}" if speaker and not body.lower().startswith(f"{speaker.lower()}:") else body)
            if not found_structured or not xml_lines:
                xml_lines = [t.strip() for t in root.itertext() if t and t.strip()]
            return _clean_transcript_text("\n".join(xml_lines))
        except ET.ParseError:
            stripped = re.sub(r"<[^>]+>", "\n", text_data)
            return _clean_transcript_text(stripped)

    return _clean_transcript_text(text_data)


def chunk_text(
    text: str,
    chunk_size: int = _DEFAULT_CHUNK_CHARS,
    overlap: int = _DEFAULT_OVERLAP_CHARS,
) -> list[str]:
    """Split cleaned text into overlapping ~2500-char windows without breaking lines abruptly."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    n = len(cleaned)
    start = 0
    safe_overlap = max(0, min(overlap, chunk_size // 3))

    while start < n:
        end = min(n, start + chunk_size)
        if end < n:
            # Prefer line break or sentence boundary in last 25% of chunk
            min_split = start + int(chunk_size * 0.65)
            split_nl = cleaned.rfind("\n", min_split, end)
            split_dot = cleaned.rfind(". ", min_split, end)
            split_at = max(split_nl, split_dot + 1 if split_dot != -1 else -1)
            if split_at > min_split:
                end = split_at
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - safe_overlap, start + 1)
    return chunks


# ── Fact Parsing ────────────────────────────────────────────────

def _parse_extracted_facts(raw_text: str) -> list[dict[str, Any]]:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    s = cleaned.find("[")
    e = cleaned.rfind("]")
    if s != -1 and e != -1 and e >= s:
        cleaned = cleaned[s : e + 1]
    data = json.loads(cleaned)
    if not isinstance(data, list):
        return []

    out: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            fact = re.sub(r"\s+", " ", str(item.get("fact") or "").strip())
            if not fact or len(fact) < 6:
                continue
            cat = normalize_category(str(item.get("category") or "general"))
            pinned_sugg = bool(item.get("pinned_suggested", False))
            out.append({
                "fact": fact,
                "category": cat,
                "pinned_suggested": pinned_sugg,
                "selected": True,
            })
        elif isinstance(item, str) and len(item.strip()) >= 6:
            out.append({
                "fact": re.sub(r"\s+", " ", item.strip()),
                "category": "general",
                "pinned_suggested": False,
                "selected": True,
            })
    return out


_TRANSPLANT_EXTRACTION_PROMPT = """Extract ONLY durable, useful, concise atomic long-term memories from this conversation/notes excerpt.
Focus on stable personal identity details, active engineering/creative projects, academic courses/exams/deadlines, tech stack or lifestyle preferences, important relationships/teammates, and recurring schedules.
Skip transient small talk, debugging noise, greetings, generic assistant explanations, and temporary tool output.

Valid categories: identity, project, academic, preference, relationship, schedule, general
Set "pinned_suggested": true ONLY for foundational facts that are always helpful across sessions (e.g. hardware specs, core degree/major, flagship project, key personal background).

Return STRICT JSON ONLY — an array of objects:
[{"fact": "concise factual statement", "category": "project", "pinned_suggested": false}]
Return [] if there are no durable facts in this excerpt.

Excerpt:
"""


# ── Engine ──────────────────────────────────────────────────────

class MemoryTransplantEngine:
    """Orchestrates parsing, chunking, cloud/local extraction, backups, and hygiene upsert."""

    def __init__(
        self,
        vector_store: Optional[VectorStore] = None,
        backup_dir: Optional[Path] = None,
        extractor_fn: Optional[Callable[[str, str], Awaitable[list[dict[str, Any]]]]] = None,
        cloud_min_delay_s: float = _CLOUD_MIN_DELAY_S,
    ) -> None:
        self._vs = vector_store
        self._backup_dir = Path(backup_dir) if backup_dir is not None else (PROJECT_ROOT / "data" / "backups")
        self._extractor_fn = extractor_fn
        self._cloud_min_delay_s = max(0.0, float(cloud_min_delay_s))
        self._last_cloud_call_at = 0.0

    def _get_vs(self) -> VectorStore:
        if self._vs is not None:
            return self._vs
        from memory.autonomous_memory import get_shared_vector_store
        self._vs = get_shared_vector_store()
        return self._vs

    async def extract_chunk_facts(self, chunk: str, mode: str = "local") -> list[dict[str, Any]]:
        """Extract durable facts from a single chunk using local Ollama or paced Gemini Lite."""
        if self._extractor_fn is not None:
            return await self._extractor_fn(chunk, mode)

        settings = get_settings()
        prompt = f"{_TRANSPLANT_EXTRACTION_PROMPT}{chunk}"
        selected_mode = (mode or "local").strip().lower()

        if selected_mode == "cloud" and settings.gemini_api_key and not settings.gemini_api_key.startswith("your-"):
            elapsed = time.monotonic() - self._last_cloud_call_at
            if self._last_cloud_call_at > 0 and elapsed < self._cloud_min_delay_s:
                await asyncio.sleep(self._cloud_min_delay_s - elapsed)
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=settings.gemini_api_key)
                self._last_cloud_call_at = time.monotonic()
                resp = await asyncio.wait_for(
                    asyncio.to_thread(
                        client.models.generate_content,
                        model=getattr(settings, "gemini_lite_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite",
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.1,
                        ),
                    ),
                    timeout=25.0,
                )
                if resp and getattr(resp, "text", None):
                    return _parse_extracted_facts(resp.text)
            except Exception as exc:
                logger.warning("Cloud transplant chunk failed (%s); falling back to local Ollama", exc)

        # Local Ollama path (or automatic cloud fallback) keeping num_ctx=8192
        try:
            import httpx
            base = getattr(settings, "ollama_base_url", "http://localhost:11434").rstrip("/")
            model = getattr(settings, "ollama_banter_model", "richardyoung/llama-3.1-8b-instruct-abliterated:latest")
            num_ctx = int(getattr(settings, "ollama_num_ctx", 8192) or 8192)
            async with httpx.AsyncClient(timeout=45.0) as hclient:
                resp = await hclient.post(
                    f"{base}/api/generate",
                    json={
                        "model": model,
                        "prompt": prompt,
                        "format": "json",
                        "stream": False,
                        "options": {"num_ctx": num_ctx, "temperature": 0.1},
                    },
                )
                if resp.status_code == 200:
                    raw = str(resp.json().get("response") or "")
                    if raw.strip():
                        return _parse_extracted_facts(raw)
        except Exception as exc:
            logger.warning("Local Ollama transplant chunk failed: %s", exc)
            raise RuntimeError(f"Extraction failed in {selected_mode} mode: {exc}") from exc

        return []

    async def run_transplant(
        self,
        raw_content: bytes | str,
        filename: str = "export.txt",
        mode: str = "local",
        dry_run: bool = False,
        job_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Parse, chunk, extract, optionally preview (dry_run), backup, and commit to ChromaDB."""
        jid = job_id or uuid.uuid4().hex[:12]
        job = {
            "job_id": jid,
            "filename": filename,
            "mode": (mode or "local").strip().lower(),
            "dry_run": bool(dry_run),
            "status": "running",
            "chunks_done": 0,
            "chunks_total": 0,
            "facts_extracted": 0,
            "added": 0,
            "updated": 0,
            "skipped_duplicates": 0,
            "errors": [],
            "backup": None,
            "extracted_facts": [],
            "created_at": _now_iso(),
            "finished_at": None,
        }
        _JOBS[jid] = job

        try:
            cleaned = parse_export_content(raw_content, filename=filename)
            chunks = chunk_text(cleaned)
            job["chunks_total"] = len(chunks)

            seen_lower: set[str] = set()
            collected: list[dict[str, Any]] = []

            for ch in chunks:
                try:
                    batch = await self.extract_chunk_facts(ch, mode=job["mode"])
                    for item in batch:
                        norm_text = re.sub(r"\s+", " ", str(item.get("fact") or "").strip())
                        if not norm_text:
                            continue
                        key = norm_text.lower()
                        if key in seen_lower:
                            continue
                        seen_lower.add(key)
                        collected.append({
                            "fact": norm_text,
                            "category": normalize_category(item.get("category")),
                            "pinned_suggested": bool(item.get("pinned_suggested", False)),
                            "selected": True,
                        })
                except Exception as exc:
                    job["errors"].append(f"Chunk {job['chunks_done'] + 1}: {exc}")
                job["chunks_done"] += 1
                job["facts_extracted"] = len(collected)

            job["extracted_facts"] = collected

            if dry_run:
                job["status"] = "preview_ready"
                job["finished_at"] = _now_iso()
                return job

            return await self.commit_job(jid)
        except Exception as exc:
            job["status"] = "failed"
            job["errors"].append(str(exc))
            job["finished_at"] = _now_iso()
            logger.exception("Memory transplant failed for job %s", jid)
            return job

    async def commit_job(
        self,
        job_id: str,
        selected_indices: Optional[list[int]] = None,
        pin_indices: Optional[list[int]] = None,
    ) -> dict[str, Any]:
        """Create pre-import backup and upsert extracted/selected facts via contradiction hygiene."""
        job = _JOBS.get(job_id)
        if not job:
            raise KeyError(f"Transplant job '{job_id}' not found")

        vs = self._get_vs()
        # Mandatory pre-import backup snapshot BEFORE modifying live records
        if job.get("backup") is None:
            job["backup"] = await asyncio.to_thread(vs.export_backup, self._backup_dir)

        facts = list(job.get("extracted_facts") or [])
        selected_set = set(selected_indices) if selected_indices is not None else None
        pin_set = set(pin_indices) if pin_indices is not None else None

        added = 0
        updated = 0
        skipped = 0

        for idx, item in enumerate(facts):
            if selected_set is not None:
                if idx not in selected_set:
                    continue
            elif item.get("selected") is False:
                continue

            pin_flag = (idx in pin_set) if pin_set is not None else bool(item.get("pinned_suggested", False))
            res = await asyncio.to_thread(
                vs.upsert_with_hygiene,
                item["fact"],
                category=item.get("category", "general"),
                source="transplant",
                pinned=pin_flag,
            )
            action = res.get("action")
            if action == "added":
                added += 1
            elif action == "updated":
                updated += 1
            elif action == "skipped_duplicate":
                skipped += 1

        job["added"] = added
        job["updated"] = updated
        job["skipped_duplicates"] = skipped
        job["status"] = "completed"
        job["dry_run"] = False
        job["finished_at"] = _now_iso()
        return job


def get_transplant_job(job_id: str) -> Optional[dict[str, Any]]:
    return _JOBS.get(job_id)


def start_background_transplant(
    raw_content: bytes | str,
    filename: str,
    mode: str = "local",
    dry_run: bool = False,
    vector_store: Optional[VectorStore] = None,
    backup_dir: Optional[Path] = None,
    extractor_fn: Optional[Callable[[str, str], Awaitable[list[dict[str, Any]]]]] = None,
) -> str:
    """Register a transplant job immediately and schedule async background execution."""
    jid = uuid.uuid4().hex[:12]
    _JOBS[jid] = {
        "job_id": jid,
        "filename": filename,
        "mode": (mode or "local").strip().lower(),
        "dry_run": bool(dry_run),
        "status": "queued",
        "chunks_done": 0,
        "chunks_total": 0,
        "facts_extracted": 0,
        "added": 0,
        "updated": 0,
        "skipped_duplicates": 0,
        "errors": [],
        "backup": None,
        "extracted_facts": [],
        "created_at": _now_iso(),
        "finished_at": None,
    }
    engine = MemoryTransplantEngine(
        vector_store=vector_store,
        backup_dir=backup_dir,
        extractor_fn=extractor_fn,
    )
    asyncio.create_task(
        engine.run_transplant(
            raw_content=raw_content,
            filename=filename,
            mode=mode,
            dry_run=dry_run,
            job_id=jid,
        )
    )
    return jid

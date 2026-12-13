"""CLI helper for bulk importing external chat logs and notes into Yui's Memory Vault."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from memory.transplant import MemoryTransplantEngine
from memory.vector_store import VectorStore


async def _run_cli(args: argparse.Namespace) -> int:
    src_path = Path(args.file)
    if not src_path.is_file():
        print(f"Error: file not found: {src_path}", file=sys.stderr)
        return 1

    raw = src_path.read_bytes()
    vs = VectorStore(path=args.chroma_dir) if args.chroma_dir else VectorStore()
    backup_dir = Path(args.backup_dir) if args.backup_dir else None
    engine = MemoryTransplantEngine(vector_store=vs, backup_dir=backup_dir)

    print(f"Transplanting '{src_path.name}' | mode={args.mode} | dry_run={args.dry_run}")
    result = await engine.run_transplant(
        raw_content=raw,
        filename=src_path.name,
        mode=args.mode,
        dry_run=args.dry_run,
    )
    summary = {
        "job_id": result["job_id"],
        "status": result["status"],
        "chunks_done": result["chunks_done"],
        "chunks_total": result["chunks_total"],
        "facts_extracted": result["facts_extracted"],
        "added": result["added"],
        "updated": result["updated"],
        "skipped_duplicates": result["skipped_duplicates"],
        "backup": result.get("backup"),
        "errors": result.get("errors") or [],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.dry_run and result.get("extracted_facts"):
        print("\nPreview facts:")
        for i, item in enumerate(result["extracted_facts"], start=1):
            pin_tag = " [PIN]" if item.get("pinned_suggested") else ""
            print(f"  {i}. [{item['category']}{pin_tag}] {item['fact']}")
    return 0 if result["status"] in {"completed", "preview_ready"} else 2


def main() -> int:
    parser = argparse.ArgumentParser(description="Bulk transplant exported chat logs & notes into Project Yui memory.")
    parser.add_argument("--file", required=True, help="Path to .json, .xml, .html, .txt, or .md file")
    parser.add_argument("--mode", choices=["local", "cloud"], default="local", help="Extractor backend")
    parser.add_argument("--dry-run", action="store_true", help="Preview extracted facts without saving")
    parser.add_argument("--chroma-dir", default=None, help="Optional ChromaDB directory override")
    parser.add_argument("--backup-dir", default=None, help="Optional backup directory override")
    args = parser.parse_args()
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())

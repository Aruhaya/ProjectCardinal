"""Cycle 14 verification suite: VectorMemoryStore hygiene/pins, Bulk Transplant, Memory Vault API & UI build."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.routes.api import router as api_router
from backend.orchestrator import Orchestrator
from brain import knowledge_lookup
from brain.live_copilot import LiveCopilotSession
from memory.chat_store import ChatStore
from memory.transplant import MemoryTransplantEngine, chunk_text, parse_export_content
from memory.vector_store import VectorMemoryStore, VectorStore


def test_vector_store_crud_pinned_dedup_and_supersede_hygiene(tmp_path):
    vs = VectorMemoryStore(path=str(tmp_path / "chroma_c14"))
    assert VectorMemoryStore is VectorStore

    # 1. Insert via upsert_with_hygiene
    r1 = vs.upsert_with_hygiene(
        "Mechanics MSE exam is scheduled for 2026-10-12 in Room 302",
        category="academic",
        source="chat",
        pinned=True,
    )
    assert r1["action"] == "added"
    assert r1["stored"] is True
    assert vs.count() == 1

    # 2. Exact/near duplicate (similarity >= 0.88) MUST skip & preserve count=1
    r_dup = vs.upsert_with_hygiene(
        "Mechanics MSE exam is scheduled for 2026-10-12 in Room 302",
        category="academic",
        source="transplant",
    )
    assert r_dup["action"] == "skipped_duplicate"
    assert r_dup["stored"] is False
    assert vs.count() == 1

    # 3. Same-category value/date update (~0.76 <= sim < 0.88) supersedes cleanly in place
    r_upd = vs.upsert_with_hygiene(
        "Mechanics MSE exam was rescheduled to 2026-11-04 in Hall A",
        category="academic",
        source="chat",
        sim_dedup=0.92,
        sim_supersede=0.70,
    )
    assert r_upd["action"] == "updated"
    assert r_upd["updated"] is True
    assert r_upd["doc_id"] == r1["doc_id"]
    assert vs.count() == 1

    # 4. Different category should NOT wrongly supersede academic entry
    r_proj = vs.upsert_with_hygiene(
        "User loves dark pastel Orbitron interface design",
        category="preference",
        source="manual",
        pinned=False,
    )
    assert r_proj["action"] == "added"
    assert vs.count() == 2

    # 5. list_memories filters, update_memory re-embeds & toggles pin, get_pinned_memories
    all_res = vs.list_memories()
    assert all_res["total_all"] == 2
    assert all_res["pinned_count"] == 1
    assert all_res["categories"]["academic"] == 1
    assert all_res["categories"]["preference"] == 1

    pinned = vs.get_pinned_memories()
    assert len(pinned) == 1
    assert "2026-11-04" in pinned[0]["text"]
    assert pinned[0]["pinned"] is True  # Pinned status preserved across supersede

    pref_only = vs.list_memories(category="preference", search="orbitron")
    assert pref_only["total"] == 1
    assert pref_only["items"][0]["id"] == r_proj["doc_id"]

    updated = vs.update_memory(r_proj["doc_id"], text="User prefers dark pastel Neon Orbitron UI", pinned=True)
    assert updated is not None
    assert updated["pinned"] is True
    assert "Neon Orbitron" in updated["text"]
    assert len(vs.get_pinned_memories()) == 2

    assert vs.delete_memory(r_proj["doc_id"]) is True
    assert vs.delete_memory("nonexistent-id") is False
    assert vs.count() == 1


@pytest.mark.asyncio
async def test_memory_transplant_parsers_dry_run_backup_and_commit(tmp_path):
    # Test all supported archive parsers cleanly
    chatgpt_json = json.dumps([
        {
            "title": "Hardware Build",
            "mapping": {
                "n1": {"message": {"author": {"role": "user"}, "create_time": 1, "content": {"parts": ["I have an RTX 5060 laptop with 24GB RAM."]}}},
                "n2": {"message": {"author": {"role": "assistant"}, "create_time": 2, "content": {"parts": ["Solid setup for local 8B inference."]}}},
            },
        }
    ])
    parsed_json = parse_export_content(chatgpt_json, "conversations.json")
    assert "RTX 5060" in parsed_json
    assert "User:" in parsed_json

    xml_export = '<chat><message role="user"><text>Building open-world game Project Horizon in Unity.</text></message></chat>'
    parsed_xml = parse_export_content(xml_export, "history.xml")
    assert "Project Horizon" in parsed_xml

    html_export = "<html><head><script>console.log('noise')</script></head><body><div>User: Favorite IDE is VS Code with Vim mode.</div></body></html>"
    parsed_html = parse_export_content(html_export, "takeout.html")
    assert "VS Code" in parsed_html
    assert "console.log" not in parsed_html

    txt_export = "[12/12/2026, 10:15 PM] - Preferred study music is lo-fi synthwave.\n---\n" * 60
    parsed_txt = parse_export_content(txt_export, "notes.txt")
    chunks = chunk_text(parsed_txt, chunk_size=500, overlap=80)
    assert len(chunks) > 2

    # Engine dry-run -> preview -> backup -> commit
    vs = VectorMemoryStore(path=str(tmp_path / "chroma_tp"))
    backup_dir = tmp_path / "backups"

    # Pre-populate one existing fact so backup captures it cleanly
    vs.upsert_with_hygiene("Pre-existing identity fact", category="identity", source="manual")

    async def fake_extractor(chunk_str: str, mode_str: str):
        return [
            {"fact": "Owns a Windows 11 laptop with RTX 5060 8GB VRAM", "category": "identity", "pinned_suggested": True},
            {"fact": "Building open-world game Project Horizon in Unity", "category": "project", "pinned_suggested": False},
            {"fact": "Pre-existing identity fact", "category": "identity", "pinned_suggested": False},
        ]

    engine = MemoryTransplantEngine(vector_store=vs, backup_dir=backup_dir, extractor_fn=fake_extractor)

    preview_job = await engine.run_transplant(chatgpt_json, filename="gemini_export.json", mode="local", dry_run=True)
    assert preview_job["status"] == "preview_ready"
    assert preview_job["facts_extracted"] == 3
    assert vs.count() == 1  # Dry run did NOT mutate ChromaDB
    assert not list(backup_dir.glob("memories_*.json"))

    # Commit excluding index 1 ("Project Horizon") to test selective preview commit
    committed = await engine.commit_job(preview_job["job_id"], selected_indices=[0, 2], pin_indices=[0])
    assert committed["status"] == "completed"
    assert committed["added"] == 1
    assert committed["skipped_duplicates"] == 1
    assert committed["backup"] is not None
    assert Path(committed["backup"]["path"]).is_file()

    # Backup captured snapshot strictly BEFORE commit added RTX 5060 fact
    bk_data = json.loads(Path(committed["backup"]["path"]).read_text(encoding="utf-8"))
    assert bk_data["count"] == 1

    # Verify committed pinned fact
    pinned = vs.get_pinned_memories()
    assert len(pinned) == 1
    assert "RTX 5060" in pinned[0]["text"]


@pytest.mark.asyncio
async def test_memory_transplant_cloud_pacing(tmp_path, monkeypatch):
    """Verify cloud Gemini extraction paces consecutive chunks >= 4.5s inside 15 RPM limit."""
    vs = VectorMemoryStore(path=str(tmp_path / "chroma_pace"))
    sleep_calls: list[float] = []

    async def fake_sleep(secs: float):
        sleep_calls.append(secs)

    monkeypatch.setattr("memory.transplant.asyncio.sleep", fake_sleep)
    monkeypatch.setattr("memory.transplant.get_settings", lambda: SimpleNamespace(
        gemini_api_key="fake-key-for-pacing-test",
        gemini_lite_model="gemini-3.5-flash-lite",
        ollama_base_url="http://127.0.0.1:11434",
        ollama_banter_model="llama",
        ollama_num_ctx=8192,
    ))

    fake_resp = SimpleNamespace(text='[{"fact": "Paced cloud fact extracted cleanly", "category": "project", "pinned_suggested": false}]')

    class FakeModels:
        def generate_content(self, **_kw):
            return fake_resp

    class FakeClient:
        def __init__(self, api_key: str):
            self.models = FakeModels()

    import google.genai as genai_mod
    monkeypatch.setattr(genai_mod, "Client", FakeClient)

    engine = MemoryTransplantEngine(vector_store=vs, backup_dir=tmp_path / "bk", cloud_min_delay_s=4.5)
    await engine.extract_chunk_facts("chunk 1", mode="cloud")
    await engine.extract_chunk_facts("chunk 2", mode="cloud")
    assert any(s >= 4.0 for s in sleep_calls)


def test_memory_vault_rest_api_isolated_tmp_path(tmp_path):
    vs = VectorMemoryStore(path=str(tmp_path / "chroma_api"))
    cs = ChatStore(db_path=str(tmp_path / "chat_api.db"))
    bk_dir = tmp_path / "backups"
    diary_file = tmp_path / "fake_yuidiary.txt"
    diary_file.write_text("Initial fake diary note\n", encoding="utf-8")

    cs.upsert_session_summary("sess_prev", "2026-12-12T10:00:00Z", "2026-12-12T10:20:00Z", 5, "- Worked on Engine", "Finish HUD", "yui")

    async def fake_ext(chunk: str, _mode: str):
        return [{"fact": "Uploaded log mentions PyTorch CUDA workflow", "category": "project", "pinned_suggested": True}]

    app = FastAPI()
    app.include_router(api_router)
    app.state.orchestrator = SimpleNamespace(
        vector_store=vs,
        chat_store=cs,
        memory_backup_dir=bk_dir,
        diary_path=diary_file,
        transplant_extractor=fake_ext,
    )

    try:
        with TestClient(app) as client:
            # 1. Create & List & Pin Edit
            r_add = client.post("/api/memory", json={"text": "Studies EXCS Engineering", "category": "academic", "pinned": False})
            assert r_add.status_code == 200
            mid = r_add.json()["doc_id"]

            r_list = client.get("/api/memory?category=academic")
            assert r_list.status_code == 200
            assert r_list.json()["total"] == 1

            r_put = client.put(f"/api/memory/{mid}", json={"pinned": True})
            assert r_put.status_code == 200
            assert r_put.json()["memory"]["pinned"] is True

            # 2. Explicit Backup
            r_bk = client.post("/api/memory/backup")
            assert r_bk.status_code == 200
            assert Path(r_bk.json()["path"]).is_file()

            # 3. Sessions & Prune
            r_sess = client.get("/api/memory/sessions")
            assert r_sess.status_code == 200
            assert len(r_sess.json()["sessions"]) == 1
            assert client.delete("/api/memory/sessions/sess_prev").status_code == 200
            assert client.get("/api/memory/sessions").json()["sessions"] == []

            # 4. Isolated Diary GET + PUT with auto-backup
            r_dget = client.get("/api/memory/diary")
            assert r_dget.status_code == 200
            assert "Initial fake diary note" in r_dget.json()["content"]

            r_dput = client.put("/api/memory/diary", json={"content": "Updated fake diary line\n"})
            assert r_dput.status_code == 200
            assert Path(r_dput.json()["backup_file"]).is_file()
            assert diary_file.read_text(encoding="utf-8") == "Updated fake diary line\n"

            # 5. Multipart file upload transplant (dry_run=True -> poll/commit)
            r_up = client.post(
                "/api/memory/transplant",
                files={"file": ("export.txt", b"User: Running PyTorch CUDA workflows locally.", "text/plain")},
                data={"mode": "local", "dry_run": "true", "sync": "true"},
            )
            assert r_up.status_code == 200
            jid = r_up.json()["job_id"]
            assert r_up.json()["job"]["status"] == "preview_ready"

            r_poll = client.get(f"/api/memory/transplant/{jid}")
            assert r_poll.status_code == 200

            r_com = client.post(f"/api/memory/transplant/{jid}/commit", json={})
            assert r_com.status_code == 200
            assert r_com.json()["job"]["added"] == 1

            # 6. Delete memory cleanup
            assert client.delete(f"/api/memory/{mid}").status_code == 200
    finally:
        cs.close()


@pytest.mark.asyncio
async def test_pinned_memories_integrated_across_main_summon_and_live(tmp_path):
    vs = VectorMemoryStore(path=str(tmp_path / "chroma_pins"))
    cs = ChatStore(db_path=str(tmp_path / "chat_pins.db"))

    try:
        vs.upsert_with_hygiene(
            "Core hardware spec: Intel Core Ultra 7 255H and RTX 5060 8GB",
            category="identity",
            source="manual",
            pinned=True,
        )

        # 1. Main Chat runtime context injects PINNED LONG-TERM MEMORIES
        orch = Orchestrator.__new__(Orchestrator)
        orch.vector_store = vs
        orch.chat_store = cs
        ctx = await orch._build_runtime_context("default")
        assert "PINNED LONG-TERM MEMORIES" in ctx
        assert "Intel Core Ultra 7 255H" in ctx

        # 2. On-demand Summon + Main lookup prioritizes pinned facts cleanly
        looked_up, sources = await knowledge_lookup.perform_knowledge_lookup(
            need_diary=False,
            need_memory=True,
            memory_query="completely unrelated banana query",
            vector_store=vs,
            chat_store=cs,
        )
        assert "memory" in sources
        assert "[PINNED/identity]" in looked_up
        assert "RTX 5060" in looked_up

        # 3. LiveCopilotSession bootstrap prioritizes pinned memories cleanly
        live = LiveCopilotSession(chat_store=cs, vector_store=vs)
        live_instr = await live._build_live_system_instruction()
        assert "PINNED MEMORIES" in live_instr
        assert "RTX 5060" in live_instr
    finally:
        cs.close()

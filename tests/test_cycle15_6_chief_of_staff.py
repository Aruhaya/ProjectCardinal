"""Cycle 15.6 verification suite:
- Cycle 15.5 visual/mobile/Electron regressions (ErrorBoundary, safeCopyText, bound_to_lan, resizable:false, StatusBar menu)
- CommsDigestStore (dedup, yesterday rollover, mark done, snapshot export)
- Gmail IMAP reader (mocked IMAP4_SSL, BODY.PEEK[], MIME decoding, promo skip, App Password space strip)
- WhatsApp Top-10 sweeper (mocked UIA 10-chat sweep with timestamps, zero compose interaction, Esc abort)
- Telegram push & chat-ID auto-detect (mocked Bot API, <=3800 chunks, zero name-dropping)
- Night Owl Idle Sweep & Auto-Lock (00:00-08:00 trigger, 20s countdown cancel, fullscreen/GPU/locked defer, LockWorkStation)
- Morning wake-up locked-screen Gmail-only + cached snapshot merge
- Standalone cloud_morning_briefing.py zero Windows imports + mocked run
"""

from __future__ import annotations

import datetime
import email.message
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import night_owl
from backend.main import create_app
from backend.orchestrator import Orchestrator
from backend.proactive import ProactiveEngine
from config.settings import PROJECT_ROOT, Settings
from memory.comms_digest import CommsDigestStore
from scripts import cloud_morning_briefing
from tools import comms_tools, gmail_reader, network_tools, telegram_push, whatsapp_sweeper


def test_mobile_error_boundary_safe_copy_status_bar_and_electron_flags():
    eb_path = PROJECT_ROOT / "ui" / "src" / "components" / "ErrorBoundary.tsx"
    clip_path = PROJECT_ROOT / "ui" / "src" / "utils" / "clipboard.ts"
    mc_src = (PROJECT_ROOT / "ui" / "src" / "components" / "MobileCompanion.tsx").read_text(encoding="utf-8")
    rd_src = (PROJECT_ROOT / "ui" / "src" / "components" / "RemoteDiagnostics.tsx").read_text(encoding="utf-8")
    sp_src = (PROJECT_ROOT / "ui" / "src" / "components" / "SummonPill.tsx").read_text(encoding="utf-8")
    sb_src = (PROJECT_ROOT / "ui" / "src" / "components" / "StatusBar.tsx").read_text(encoding="utf-8")

    assert eb_path.is_file()
    assert clip_path.is_file()
    assert "ErrorBoundary" in mc_src
    assert "navigator.clipboard.writeText" not in rd_src
    assert "navigator.clipboard.writeText" not in sp_src
    assert "safeCopyText" in rd_src and "safeCopyText" in sp_src
    assert "whitespace-nowrap" in sb_src
    assert "truncate" not in sb_src.split("PROJECT YUI")[0].splitlines()[-2]

    # bound_to_lan in network_tools & electron BrowserWindow non-resizable sliver prevention
    info = network_tools.get_remote_access_info(include_token=False, tailscale_json_override='{"BackendState":"Stopped"}')
    assert "bound_to_lan" in info
    assert isinstance(info["bound_to_lan"], bool)

    main_js = (PROJECT_ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
    for flag in ("resizable: false", "thickFrame: false", "useContentSize: true", "setBounds(bounds)"):
        assert flag in main_js

    res = subprocess.run(["node", "--check", str(PROJECT_ROOT / "desktop" / "main.js")], capture_output=True, text=True, timeout=10)
    assert res.returncode == 0, res.stderr


def test_comms_digest_dedup_rollover_done_and_snapshot(tmp_path):
    db = CommsDigestStore(db_path=tmp_path / "comms.db")
    try:
        msgs = [
            {
                "source": "gmail",
                "chat_name": "Gmail Inbox",
                "sender": "exam-cell@vit.edu",
                "subject": "Mechanics Mid-Sem Exam Notice",
                "body": "Exam scheduled tomorrow 09:30 AM. Submit admit card.",
                "sent_at": "2026-12-12T18:00:00+05:30",
            },
            {
                "source": "whatsapp",
                "chat_name": "FE - EXCS Notice",
                "sender": "CR",
                "subject": "",
                "body": "Submit lab journal by 2026-12-13 5:00 PM",
                "sent_at": "18:05",
            },
        ]
        r1 = db.upsert_messages(msgs)
        assert r1 == {"total": 2, "inserted": 2}
        r2 = db.upsert_messages(msgs)
        assert r2 == {"total": 2, "inserted": 0}

        # Rollover from yesterday + item due today
        db.upsert_action_items([
            {
                "source": "whatsapp",
                "chat_name": "FE - EXCS Notice",
                "title": "Submit Engineering Mechanics assignment for User Arghya",
                "due_date": "2026-12-13",
                "due_time": "17:00",
                "priority": "high",
                "created_date": "2026-12-12",
            },
            {
                "source": "gmail",
                "chat_name": "Gmail Inbox",
                "title": "Download Physics tutorial sheet",
                "due_date": "2026-12-14",
                "due_time": "",
                "priority": "medium",
                "created_date": "2026-12-13",
            },
        ], today_str="2026-12-13")

        mirror = tmp_path / "mirror.json"
        mirror.write_text(json.dumps({
            "quests": [{"id": "q1", "title": "Finish Lab Journal", "due": "2026-12-14"}]
        }), encoding="utf-8")

        br = db.get_rollover_and_today_briefing(today_str="2026-12-13", planner_mirror_path=mirror)
        assert len(br["carried_over_from_yesterday"]) == 1
        assert "arghya" not in br["carried_over_from_yesterday"][0]["title"].lower()
        assert len(br["due_soon"]) == 1
        assert len(br["planner_deadlines"]) == 1

        # Re-upserting identical item preserves title cleanly; marking done prevents resurrection
        item_id = br["carried_over_from_yesterday"][0]["id"]
        done = db.mark_action_item_done(item_id)
        assert done is not None and done["status"] == "done"

        db.upsert_action_items([
            {
                "source": "whatsapp",
                "chat_name": "FE - EXCS Notice",
                "title": "Submit Engineering Mechanics assignment for User Arghya",
                "due_date": "2026-12-13",
                "priority": "high",
                "created_date": "2026-12-13",
            }
        ], today_str="2026-12-13")
        assert all(it["id"] != item_id for it in db.list_action_items(status="open"))

        snap_path = db.export_cloud_snapshot(path=tmp_path / "morning_snapshot.json", today_str="2026-12-13", planner_mirror_path=mirror)
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        assert snap["today"] == "2026-12-13"
        assert "arghya" not in json.dumps(snap).lower()
    finally:
        db.close()


def test_gmail_reader_readonly_peek_and_space_strip(tmp_path):
    assert gmail_reader.strip_app_password("abcd efgh ijkl mnop") == "abcdefghijklmnop"
    s = Settings(gmail_app_password="abcd efgh ijkl mnop")
    assert s.gmail_app_password == "abcdefghijklmnop"

    # Build two sample MIME emails: one real academic notice, one promotional spam
    msg_exam = email.message.EmailMessage()
    msg_exam["From"] = "Academic Office <office@college.edu>"
    msg_exam["Subject"] = "=?utf-8?q?Important_Exam_Schedule_Notice?="
    msg_exam["Date"] = "Sat, 12 Dec 2026 14:20:00 +0530"
    msg_exam.set_content("Engineering Mechanics viva on 2026-12-14 at 10:00 AM.")

    msg_promo = email.message.EmailMessage()
    msg_promo["From"] = "Deals <promo@shop.example>"
    msg_promo["Subject"] = "Flash Sale 70% OFF Today!"
    msg_promo["List-Unsubscribe"] = "<mailto:unsub@shop.example>"
    msg_promo["Date"] = "Sat, 12 Dec 2026 12:00:00 +0530"
    msg_promo.set_content("Limited time offer! Click to unsubscribe or shop now for promo code.")

    fetch_queries: list[str] = []

    class _FakeIMAP:
        def __init__(self, host, port, timeout=15):
            assert host == "imap.gmail.com" and port == 993
            self.readonly_flag = None

        def login(self, user, pw):
            assert user == "student@gmail.com" and pw == "abcdefghijklmnop"
            return ("OK", [b"Logged in"])

        def select(self, mailbox="INBOX", readonly=False):
            self.readonly_flag = readonly
            return ("OK", [b"2"])

        def search(self, charset, criterion):
            assert self.readonly_flag is True
            return ("OK", [b"1 2"])

        def fetch(self, seq_id, parts):
            fetch_queries.append(parts)
            raw = msg_exam.as_bytes() if seq_id == b"2" else msg_promo.as_bytes()
            return ("OK", [(b"1 (BODY[] {100})", raw)])

        def close(self): pass
        def logout(self): pass

    db = CommsDigestStore(db_path=tmp_path / "gmail.db")
    try:
        res = gmail_reader.fetch_gmail_inbox(
            gmail_address="student@gmail.com",
            app_password="abcd efgh ijkl mnop",
            max_messages=20,
            digest_store=db,
            imap_cls=_FakeIMAP,
        )
        assert res["ok"] is True
        assert res["fetched_count"] == 2
        assert res["skipped_promo"] == 1
        assert res["stored_count"] == 1
        assert all(q == "(BODY.PEEK[])" for q in fetch_queries)
        assert "Exam Schedule Notice" in res["messages"][0]["subject"]
    finally:
        db.close()


def test_whatsapp_top10_sweeper_mocked_and_esc_abort(tmp_path):
    compose_touched = {"count": 0}

    class _Rect:
        def __init__(self, l, t, r, b):
            self.left, self.top, self.right, self.bottom = l, t, r, b

    class _Ctrl:
        def __init__(self, ctype, name, rect, aid="", children=None, on_select=None, fragments=None):
            self.ControlTypeName = ctype
            self.Name = name
            self.BoundingRectangle = _Rect(*rect)
            self.AutomationId = aid
            self._children = children or []
            self._on_select = on_select
            self._frags = fragments or []

        def GetChildren(self):
            return self._children

        def Exists(self, *_a):
            return True

        def GetSelectionItemPattern(self):
            ctrl = self
            class _Sel:
                def Select(self_s):
                    if ctrl._on_select:
                        ctrl._on_select(ctrl.Name)
            return _Sel()

        def GetScrollPattern(self):
            return None

    active_chat = {"name": ""}
    compose_box = _Ctrl("EditControl", "Type a message", (450, 720, 1100, 770), aid="Composer", on_select=lambda _n: compose_touched.__setitem__("count", 1))

    sidebar_rows = [
        _Ctrl("ListItemControl", f"College Group {i}", (20, 80 + i * 50, 360, 125 + i * 50), on_select=lambda n: active_chat.__setitem__("name", n))
        for i in range(1, 12)  # 11 chats -> verifies cap at 10
    ]

    msg_pane = _Ctrl("ListControl", "Messages", (420, 80, 1150, 700), children=[
        _Ctrl("ListItemControl", "Notice: Assignment due tomorrow 10:00 AM", (440, 200, 1080, 250)),
        _Ctrl("ListItemControl", "10:05 AM", (440, 260, 1080, 300)),
        compose_box,
    ])
    wa_window = _Ctrl("WindowControl", "WhatsApp", (0, 0, 1200, 800), children=sidebar_rows + [msg_pane])

    class _FakeInit:
        def __enter__(self): return self
        def __exit__(self, *a): pass

    fake_auto = SimpleNamespace(
        UIAutomationInitializerInThread=lambda: _FakeInit(),
        WindowControl=lambda **_kw: wa_window,
    )

    db = CommsDigestStore(db_path=tmp_path / "wa.db")
    try:
        res = whatsapp_sweeper.sweep_top_whatsapp_chats(
            top_chats=10,
            msgs_per_chat=25,
            digest_store=db,
            uia_module=fake_auto,
            sleep_fn=lambda _s: None,
        )
        assert res["ok"] is True
        assert res["chats_swept"] == 10
        assert compose_touched["count"] == 0
        assert res["messages_stored"] >= 10

        # Esc / abort_event cleanly stops immediately
        ev = threading.Event()
        ev.set()
        res_abort = whatsapp_sweeper.sweep_top_whatsapp_chats(
            top_chats=10,
            abort_event=ev,
            digest_store=db,
            uia_module=fake_auto,
            sleep_fn=lambda _s: None,
        )
        assert res_abort["aborted"] is True
        assert res_abort["chats_swept"] == 0
    finally:
        db.close()


def test_telegram_push_detect_and_zero_namedrop():
    def fake_get(url, params=None, timeout=10.0):
        assert "/getUpdates" in url
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "ok": True,
                "result": [{"message": {"chat": {"id": 987654321, "type": "private", "username": "arghya_dev"}, "text": "hi"}}],
            },
        )

    det = telegram_push.detect_telegram_chat_id(bot_token="123456:TESTTOKEN", http_get=fake_get)
    assert det["ok"] is True
    assert det["chat_id"] == "987654321"

    sent_payloads: list[dict] = []

    def fake_post(url, json=None, timeout=12.0):
        assert "/sendMessage" in url
        sent_payloads.append(json)
        return SimpleNamespace(status_code=200, json=lambda: {"ok": True})

    long_text = "User Arghya's Morning Briefing:\n" + ("\n".join(f"- Task {i}: submit lab report" for i in range(1, 180)))
    res = telegram_push.send_telegram_briefing(long_text, bot_token="123456:TESTTOKEN", chat_id="987654321", http_post=fake_post)
    assert res["ok"] is True
    assert res["chunks_sent"] >= 2
    assert all(len(p["text"]) <= 3800 for p in sent_payloads)
    assert all("arghya" not in p["text"].lower() for p in sent_payloads)


@pytest.mark.asyncio
async def test_night_owl_countdown_defer_lock_and_morning_locked_delivery(tmp_path):
    pe = ProactiveEngine(
        prefs_path=tmp_path / "prefs.json",
        state_path=tmp_path / "state.json",
        planner_mirror_path=tmp_path / "mirror.json",
        reminders_db_path=tmp_path / "rem.db",
        chat_db_path=tmp_path / "chat.db",
    )
    db = CommsDigestStore(db_path=tmp_path / "comms.db")
    try:
        # Pre-seed overnight WA message & rollover task
        db.upsert_action_items([{
            "source": "whatsapp",
            "chat_name": "EXCS Notice",
            "title": "Submit Workshop Sheet",
            "due_date": "2026-12-13",
            "priority": "high",
            "created_date": "2026-12-12",
        }], today_str="2026-12-12")

        awake_calls: list[bool] = []
        lock_calls: list[str] = []
        ws_events: list[dict] = []
        sweep_calls: list[dict] = []

        async def fake_sweep(**kwargs):
            sweep_calls.append(kwargs)
            return {"status": "ok", "items_extracted": 0}

        night_time = datetime.datetime(2026, 12, 13, 2, 15)  # 02:15 AM inside 00:00-08:00

        # 1. Defers when fullscreen/GPU-busy
        ctl_busy = night_owl.NightOwlController(
            proactive_engine=pe,
            digest_store=db,
            idle_fn=lambda: 1000.0,
            locked_fn=lambda: False,
            busy_fn=lambda: True,
        )
        res_busy = await ctl_busy.maybe_run_night_owl(now_dt=night_time, countdown_seconds=2)
        assert res_busy["triggered"] is False and res_busy["reason"] == "fullscreen_or_gpu_busy"

        # 2. Defers when already locked
        ctl_locked = night_owl.NightOwlController(
            proactive_engine=pe,
            digest_store=db,
            idle_fn=lambda: 1000.0,
            locked_fn=lambda: True,
            busy_fn=lambda: False,
        )
        res_locked = await ctl_locked.maybe_run_night_owl(now_dt=night_time, countdown_seconds=2)
        assert res_locked["triggered"] is False and res_locked["reason"] == "already_locked"

        # 3. Cancels cleanly when idle drops <5s mid-countdown (NO sweep, NO lock)
        ticks = {"n": 0}
        def fake_idle_cancel():
            ticks["n"] += 1
            return 1000.0 if ticks["n"] <= 2 else 1.0

        ctl_cancel = night_owl.NightOwlController(
            proactive_engine=pe,
            digest_store=db,
            idle_fn=fake_idle_cancel,
            locked_fn=lambda: False,
            busy_fn=lambda: False,
            awake_fn=lambda b: awake_calls.append(b),
            lock_fn=lambda: lock_calls.append("locked") or True,
            sweep_fn=fake_sweep,
            broadcast_fn=lambda p: ws_events.append(p),
            sleep_fn=lambda _s: None,
        )
        res_cancel = await ctl_cancel.maybe_run_night_owl(now_dt=night_time, countdown_seconds=3)
        assert res_cancel["triggered"] is False and res_cancel["reason"] == "cancelled_by_user_activity"
        assert sweep_calls == []
        assert lock_calls == []
        assert any(e.get("cancelled") is True for e in ws_events)

        # 4. Full successful Night Owl sweep + snapshot + LockWorkStation + max once/night
        ws_events.clear()
        ctl_ok = night_owl.NightOwlController(
            proactive_engine=pe,
            digest_store=db,
            idle_fn=lambda: 1200.0,
            locked_fn=lambda: False,
            busy_fn=lambda: False,
            awake_fn=lambda b: awake_calls.append(b),
            lock_fn=lambda: lock_calls.append("locked") or True,
            sweep_fn=fake_sweep,
            broadcast_fn=lambda p: ws_events.append(p),
            sleep_fn=lambda _s: None,
        )
        res_ok = await ctl_ok.maybe_run_night_owl(now_dt=night_time, now_ts=10000.0, countdown_seconds=2)
        assert res_ok["triggered"] is True
        assert res_ok["locked"] is True
        assert res_ok["telegram_sent"] is False
        assert awake_calls == [True, False]
        assert lock_calls == ["locked"]
        assert len(sweep_calls) == 1

        # Same night second attempt is blocked by max-once-per-night guard
        res_again = await ctl_ok.maybe_run_night_owl(now_dt=night_time, now_ts=11000.0, countdown_seconds=2)
        assert res_again["triggered"] is False and res_again["reason"] == "already_ran_tonight"

        # 5. Morning 07:30 wake-up while workstation is LOCKED runs Gmail-only + merges overnight WA ledger + pushes Telegram, skips TTS
        tg_pushed: list[str] = []
        spoke_lines: list[str] = []
        morning_sweeps: list[dict] = []

        async def fake_morning_sweep(**kwargs):
            morning_sweeps.append(kwargs)
            return {"status": "ok", "items_extracted": 0}

        morning_dt = datetime.datetime(2026, 12, 13, 7, 30)
        assert pe.should_run_morning_wakeup(now_dt=morning_dt) is True

        m_res = await pe.run_morning_wakeup_cycle(
            is_locked_fn=lambda: True,
            sweep_fn=fake_morning_sweep,
            telegram_send_fn=lambda txt: tg_pushed.append(txt) or {"ok": True, "chunks_sent": 1},
            speak_fn=lambda txt: spoke_lines.append(txt),
            digest_store=db,
            now_dt=morning_dt,
            now_ts=20000.0,
        )
        assert m_res["locked"] is True
        assert m_res["include_whatsapp"] is False
        assert morning_sweeps[0]["include_gmail"] is True and morning_sweeps[0]["include_whatsapp"] is False
        assert len(tg_pushed) == 1
        assert "Submit Workshop Sheet" in tg_pushed[0]
        assert "arghya" not in tg_pushed[0].lower()
        assert spoke_lines == []
        assert pe.should_run_morning_wakeup(now_dt=morning_dt) is False
    finally:
        db.close()


def test_cloud_morning_worker_zero_windows_deps_and_mocked_run(tmp_path):
    cloud_src = (PROJECT_ROOT / "scripts" / "cloud_morning_briefing.py").read_text(encoding="utf-8")
    for win_mod in ("win32gui", "ctypes.windll", "uiautomation", "mss", "sounddevice"):
        assert win_mod not in cloud_src

    wf_path = PROJECT_ROOT / ".github" / "workflows" / "morning_briefing.yml"
    assert wf_path.is_file() and 'cron: "0 2 * * *"' in wf_path.read_text(encoding="utf-8")

    snap_file = tmp_path / "snapshot.json"
    snap_file.write_text(json.dumps({
        "carried_over_from_yesterday": [{"title": "Review Mechanics assignment"}],
        "urgent_messages": [{"source": "whatsapp", "chat_name": "EXCS", "snippet": "Room 304 changed for lab"}],
    }), encoding="utf-8")

    msg = email.message.EmailMessage()
    msg["From"] = "registrar@college.edu"
    msg["Subject"] = "Final Timetable Notice"
    msg["Date"] = "Sun, 13 Dec 2026 06:15:00 +0530"
    msg.set_content("Updated exam timetable attached.")

    class _CloudIMAP:
        def __init__(self, *a, **kw): pass
        def login(self, *a): return ("OK", [])
        def select(self, *a, **kw): return ("OK", [b"1"])
        def search(self, *a): return ("OK", [b"1"])
        def fetch(self, *a): return ("OK", [(b"1 (BODY[] {100})", msg.as_bytes())])
        def close(self): pass
        def logout(self): pass

    tg_sent: list[str] = []

    class _FakeResp:
        def __init__(self, obj): self._obj = obj
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return json.dumps(self._obj).encode("utf-8")

    def fake_urlopen(req, timeout=15):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "/sendMessage" in url:
            body = json.loads(req.data.decode("utf-8"))
            tg_sent.append(body["text"])
            return _FakeResp({"ok": True})
        raise RuntimeError(f"Unexpected URL {url}")

    res = cloud_morning_briefing.run_cloud_morning_worker(
        env={
            "GMAIL_ADDRESS": "student@gmail.com",
            "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop",
            "TELEGRAM_BOT_TOKEN": "123:ABC",
            "TELEGRAM_CHAT_ID": "999",
            "GEMINI_API_KEY": "",
        },
        imap_cls=_CloudIMAP,
        urlopen_fn=fake_urlopen,
        local_snapshot_path=snap_file,
    )
    assert res["ok"] is True
    assert res["email_count"] == 1
    assert res["has_snapshot"] is True
    assert "Review Mechanics assignment" in tg_sent[0]
    assert "Final Timetable Notice" in tg_sent[0]
    assert "arghya" not in tg_sent[0].lower()


def test_chief_api_masks_secrets_and_blocks_remote_cred_writes(monkeypatch):
    from config.settings import get_settings

    monkeypatch.setenv("GMAIL_APP_PASSWORD", "dummyapppw123456")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999999:DUMMY_BOT_TOKEN_SECRET_XYZ")
    get_settings.cache_clear()
    try:
        app = create_app()
        client = TestClient(app)

        r_status = client.get("/api/chief-of-staff/status")
        assert r_status.status_code == 200
        body = r_status.json()
        raw_dump = json.dumps(body)
        assert "dummyapppw123456" not in raw_dump
        assert "DUMMY_BOT_TOKEN_SECRET_XYZ" not in raw_dump

        # Remote request to save credentials MUST be blocked 401/403
        r_rem = client.post(
            "/api/chief-of-staff/credentials",
            json={"gmail_address": "evil@example.com"},
            headers={"x-forwarded-for": "203.0.113.5"},
        )
        assert r_rem.status_code in {401, 403}
    finally:
        get_settings.cache_clear()

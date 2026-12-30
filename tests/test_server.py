"""HTTP and WebSocket API tests.

The app is built around a real kernel with a scripted model provider, a real SQLite
database and the real tool registry â€” the same wiring the desktop UI talks to.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from scripted_provider import ScriptedProvider

from arc.config import Settings
from arc.core.kernel import Kernel
from arc.llm.manager import ModelManager
from arc.memory import open_memory
from arc.security.policy import SecurityPolicy
from arc.server.app import create_app
from arc.types import Risk


def make_app(tmp_path, *, threshold: Risk = Risk.CRITICAL):
    settings = Settings(
        data_dir=tmp_path / "data",
        providers=[
            {
                "id": "stub",
                "label": "Stub",
                "base_url": "http://stub.invalid/v1",
                "api_key": "x",
                "models": [
                    {
                        "id": "stub-model",
                        "roles": ["reasoning", "coding", "fast", "vision"],
                        "supports_tools": True,
                        "supports_vision": True,
                    }
                ],
            }
        ],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,  # type: ignore[call-arg]
        voice={"enabled": False},
    )
    settings.security.approval_threshold = threshold
    settings.loop.adaptive_planning = False
    settings.ensure_dirs()
    provider = ScriptedProvider(settings.providers[0])
    llm = ModelManager(settings, providers={"stub": provider})
    memory = open_memory(settings)
    kernel = Kernel(settings, memory=memory, llm=llm)
    app = create_app(settings, kernel=kernel, enable_voice=False)
    app.state.kernel = kernel
    return app, kernel, provider


@pytest.fixture
def client(tmp_path):
    app, kernel, provider = make_app(tmp_path)
    with TestClient(app) as test_client:
        test_client.kernel = kernel  # type: ignore[attr-defined]
        test_client.provider = provider  # type: ignore[attr-defined]
        yield test_client


# ---------------------------------------------------------------------------
# system
# ---------------------------------------------------------------------------


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["app"] == "A.R.C"
    assert body["tools"] > 20


def test_status_and_doctor(client):
    status = client.get("/api/status").json()
    assert status["providers"] == ["stub"]

    doctor = client.get("/api/doctor").json()
    assert "capabilities" in doctor
    assert doctor["capabilities"]["model"]["state"] in {"unverified", "ready"}
    assert doctor["capabilities"]["memory"]["state"] == "ready"


def test_settings_are_readable_and_patchable(client):
    settings = client.get("/api/settings").json()
    assert settings["app_name"] == "A.R.C"

    response = client.patch("/api/settings", json={"loop_max_tool_calls": 42})
    assert response.status_code == 200
    assert response.json()["changed"] == ["loop.max_tool_calls"]
    assert client.get("/api/settings").json()["loop"]["max_tool_calls"] == 42


def test_security_policy_is_never_patchable(client):
    # There is no endpoint that accepts a policy change, by design.
    response = client.patch("/api/settings", json={"approval_threshold": "low"})
    assert response.status_code == 200
    assert response.json()["changed"] == []
    policy = client.get("/api/security/policy").json()
    assert policy["approval_threshold"] == "critical"


# ---------------------------------------------------------------------------
# chat
# ---------------------------------------------------------------------------


def test_chat_wait_returns_a_full_outcome(client, tmp_path):
    response = client.post(
        "/api/chat",
        json={"text": "please write server-note.txt", "wait": True, "cwd": str(tmp_path)},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["mission"]["status"] == "completed"
    assert (tmp_path / "server-note.txt").exists()


def test_chat_without_wait_returns_immediately(client):
    response = client.post("/api/chat", json={"text": "hello there", "wait": False})
    assert response.status_code == 200
    assert response.json()["accepted"] is True
    assert response.json()["session_id"].startswith("ses_")


def test_session_history_after_a_turn(client, tmp_path):
    result = client.post(
        "/api/chat", json={"text": "hello there", "wait": True, "cwd": str(tmp_path)}
    ).json()
    session_id = result["session_id"]

    history = client.get(f"/api/sessions/{session_id}").json()
    assert [message["role"] for message in history["messages"]] == ["user", "assistant"]


# ---------------------------------------------------------------------------
# missions
# ---------------------------------------------------------------------------


def test_mission_listing_and_report(client, tmp_path):
    result = client.post(
        "/api/chat",
        json={"text": "please write mission-report.txt", "wait": True, "cwd": str(tmp_path)},
    ).json()
    mission_id = result["mission"]["id"]

    listing = client.get("/api/missions").json()
    assert mission_id in [mission["id"] for mission in listing["missions"]]

    report = client.get(f"/api/missions/{mission_id}").json()
    assert report["mission"]["id"] == mission_id
    assert len(report["steps"]) == 2
    assert report["progress"]["done"] == 2


def test_reports_overview(client):
    overview = client.get("/api/reports/overview").json()
    assert "memory" in overview and "tools" in overview
    assert overview["tools"]["registered"] > 20


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------


def test_tools_inventory(client):
    body = client.get("/api/tools").json()
    names = {item["name"] for item in body["tools"]}
    assert "fs_read" in names and "ui_tree" in names and "browser_open" in names
    assert body["stats"]["registered"] == len(body["tools"])


def test_run_tool_directly(client, tmp_path):
    response = client.post(
        "/api/tools/system_info/run", json={"args": {"section": "os"}}
    )
    assert response.status_code == 200
    result = response.json()
    assert result["ok"] is True
    assert result["data"]["os"]["platform"] == "Windows"


def test_unknown_tool_is_404(client):
    assert client.post("/api/tools/nope/run", json={"args": {}}).status_code == 404


# ---------------------------------------------------------------------------
# memory
# ---------------------------------------------------------------------------


def test_memory_crud_and_search(client):
    created = client.post(
        "/api/memory/notes",
        json={"content": "The server port is 8760", "kind": "fact", "title": "port"},
    ).json()
    note_id = created["note"]["id"]
    assert created["created"] is True

    listing = client.get("/api/memory/notes").json()
    assert note_id in [note["id"] for note in listing["notes"]]

    search = client.get("/api/memory/search", params={"q": "which port does the server use"}).json()
    assert search["hits"]
    assert "8760" in search["hits"][0]["note"]["content"]

    updated = client.patch(f"/api/memory/notes/{note_id}", json={"salience": 0.9}).json()
    assert updated["note"]["salience"] == pytest.approx(0.9)

    deleted = client.delete(f"/api/memory/notes/{note_id}").json()
    assert deleted["deleted"] >= 1
    assert client.get("/api/memory/notes").json()["notes"] == []


def test_preferences_roundtrip(client):
    client.put("/api/memory/preferences/theme", json={"value": "dark"})
    preferences = client.get("/api/memory/preferences").json()["preferences"]
    assert any(item["key"] == "theme" for item in preferences)
    client.delete("/api/memory/preferences/theme")
    assert client.get("/api/memory/preferences").json()["preferences"] == []


# ---------------------------------------------------------------------------
# approvals over HTTP
# ---------------------------------------------------------------------------


def test_approval_decision_endpoint(client):
    kernel = client.kernel
    broker = kernel.approvals
    settings = kernel.settings
    settings.security.approval_threshold = Risk.HIGH
    settings.security.approval_timeout_s = 30.0
    kernel.policy = SecurityPolicy(settings)
    kernel.registry.policy = kernel.policy

    async def request_approval():
        return await broker.request(
            tool="fs_delete", risk=Risk.HIGH, summary="delete a file", args={"paths": ["x"]}
        )

    portal = client.portal  # type: ignore[attr-defined]

    def start() -> str:
        # Return a plain string so the portal does not await the task.
        asyncio.ensure_future(request_approval())
        return "started"

    assert portal.call(start) == "started"

    decided = None
    for _ in range(200):
        pending = client.get("/api/security/approvals").json()["pending"]
        if pending:
            approval_id = pending[0]["id"]
            decided = client.post(
                f"/api/security/approvals/{approval_id}",
                json={"granted": True, "reason": "test"},
            ).json()
            break
        import time

        time.sleep(0.02)

    assert decided is not None and decided["granted"] is True
    import time as _time

    deadline = _time.time() + 5
    while _time.time() < deadline:
        history = client.get("/api/security/approvals", params={"status": "approved"}).json()["history"]
        if history:
            assert history[0]["status"] == "approved"
            return
        _time.sleep(0.05)
    raise AssertionError("the approval decision was not recorded")


# ---------------------------------------------------------------------------
# websocket
# ---------------------------------------------------------------------------


def test_websocket_streams_replay_and_answers_ping(client):
    with client.websocket_connect("/ws") as websocket:
        # The replay buffer carries the kernel start event.
        first = websocket.receive_json()
        assert "kind" in first

        websocket.send_json({"type": "ping", "ts": 1})
        seen_pong = False
        for _ in range(200):
            message = websocket.receive_json()
            if message.get("kind") == "pong":
                seen_pong = True
                break
        assert seen_pong


def test_websocket_control_messages_are_validated(client):
    with client.websocket_connect("/ws") as websocket:
        websocket.send_text("not json")
        for _ in range(200):
            message = websocket.receive_json()
            if message.get("kind") == "error":
                assert "invalid JSON" in message["data"]["message"]
                return
        raise AssertionError("expected an error frame for invalid JSON")

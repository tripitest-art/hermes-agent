"""``kanban_complete`` (the worker tool) requires its own self-check.

The kernel gate is covered in ``tests/hermes_cli/test_kanban_self_check.py``;
these tests prove the tool wires it up and hands the worker an actionable
retry instead of a closed card.
"""
from __future__ import annotations

import json

import pytest


@pytest.fixture
def worker_env(monkeypatch, tmp_path):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_PROFILE", "test-worker")
    monkeypatch.delenv("HERMES_SESSION_ID", raising=False)
    from pathlib import Path as _Path
    monkeypatch.setattr(_Path, "home", lambda: tmp_path)

    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc
    kb._INITIALIZED_PATHS.clear()
    kb.init_db()
    conn = kbc.connect()
    try:
        tid = kb.create_task(conn, title="self-check card", body="ship the thing",
                             assignee="test-worker")
        kb.claim_task(conn, tid)
        run_id = kb._current_run_id(conn, tid)
    finally:
        conn.close()
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(run_id))
    return tid


def _status(tid: str) -> str:
    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc
    with kbc.connect() as conn:
        return conn.execute("SELECT status FROM tasks WHERE id = ?", (tid,)).fetchone()["status"]


def test_complete_without_self_check_is_refused_with_the_retry_shape(worker_env):
    from tools import kanban_tools as kt
    out = json.loads(kt._handle_complete({"summary": "done"}))
    assert out.get("error"), out
    assert "self_check" in out["error"]
    assert "still in-flight" in out["error"]
    assert _status(worker_env) == "running"


def test_complete_with_failing_self_check_is_refused(worker_env):
    from tools import kanban_tools as kt
    out = json.loads(kt._handle_complete({
        "summary": "done",
        "metadata": {"self_check": {"verdict": "fail",
                                    "reason": "the second requirement is not implemented",
                                    "criteria": ["second requirement"]}},
    }))
    assert out.get("error"), out
    assert _status(worker_env) == "running"


def test_complete_with_passing_self_check_succeeds(worker_env):
    from tools import kanban_tools as kt
    out = json.loads(kt._handle_complete({
        "summary": "done",
        "metadata": {"self_check": {
            "verdict": "pass",
            "reason": "title and body checked; the deliverable ships and the tests pass",
            "criteria": ["ship the thing", "tests pass"],
        }},
    }))
    assert out.get("ok") is True, out
    assert _status(worker_env) == "done"

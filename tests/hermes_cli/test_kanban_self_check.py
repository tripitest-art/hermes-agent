"""The completion self-check: a worker grades its work against the card.

``complete_task(require_self_check=True)`` is the worker/tool path. A missing,
malformed or failing ``metadata.self_check`` must leave the card in-flight —
never done — and a passing one must be recorded with the card revision it was
graded against. Declared PR acceptance keeps running afterwards.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_self_check as sc


PASSING = {
    "verdict": "pass",
    "reason": "re-read title and body; every requirement is implemented and covered by tests",
    "criteria": ["requirement one", "requirement two"],
}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    db_path = kb.kanban_db_path(board="default")
    kb._INITIALIZED_PATHS.discard(str(db_path.resolve()))
    kb.init_db()
    with kbc.connect() as c:
        yield c


def _ready_task(conn, **kwargs) -> str:
    tid = kb.create_task(conn, title="demo card", body="do the thing", assignee="coder", **kwargs)
    assert kb.claim_task(conn, tid, claimer=kb._claimer_id()) is not None
    return tid


def _events(conn, tid) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT kind, payload FROM task_events WHERE task_id = ? ORDER BY id", (tid,)
    ).fetchall()]


def _status(conn, tid) -> str:
    return conn.execute("SELECT status FROM tasks WHERE id = ?", (tid,)).fetchone()["status"]


# ---------------------------------------------------------------------------
# Refusals: the check did not pass, so nothing completes
# ---------------------------------------------------------------------------

def test_worker_completion_without_self_check_is_refused(conn):
    tid = _ready_task(conn)
    with pytest.raises(kb.SelfCheckError) as excinfo:
        kb.complete_task(conn, tid, summary="done", require_self_check=True)
    assert excinfo.value.classification == "missing"
    assert _status(conn, tid) == "running"
    kinds = [e["kind"] for e in _events(conn, tid)]
    assert "completion_blocked_self_check" in kinds
    assert "completed" not in kinds


@pytest.mark.parametrize("self_check", [
    {"verdict": "fail", "reason": "criterion two is not implemented yet", "criteria": ["one"]},
    {"verdict": "maybe", "reason": "unsure whether this matches the body", "criteria": ["one"]},
    {"verdict": "pass", "reason": "done", "criteria": ["one"]},
    {"verdict": "pass", "reason": "looks fine to me, all good", "criteria": []},
    {"verdict": "pass", "reason": "looks fine to me, all good", "criteria": "one"},
    "all good",
])
def test_unsatisfied_self_check_never_completes(conn, self_check):
    tid = _ready_task(conn)
    with pytest.raises(kb.SelfCheckError):
        kb.complete_task(conn, tid, summary="done", metadata={"self_check": self_check},
                         require_self_check=True)
    assert _status(conn, tid) == "running"
    assert "completed" not in [e["kind"] for e in _events(conn, tid)]


def test_fail_verdict_is_refused_even_without_the_worker_flag(conn):
    """A card is never closed over its own recorded verdict (CLI/script path)."""
    tid = _ready_task(conn)
    with pytest.raises(kb.SelfCheckError) as excinfo:
        kb.complete_task(conn, tid, summary="done",
                         metadata={"self_check": {"verdict": "fail",
                                                  "reason": "the tests are still red",
                                                  "criteria": ["green tests"]}})
    assert excinfo.value.classification == "fail"
    assert _status(conn, tid) == "running"


def test_refusal_message_names_the_retry_shape(conn):
    tid = _ready_task(conn)
    with pytest.raises(kb.SelfCheckError) as excinfo:
        kb.complete_task(conn, tid, summary="done", require_self_check=True)
    assert "self_check" in str(excinfo.value)
    assert "verdict" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Passing check: completes and records the graded revision
# ---------------------------------------------------------------------------

def test_passing_self_check_completes_and_stamps_the_card_revision(conn):
    tid = _ready_task(conn)
    assert kb.complete_task(conn, tid, summary="done", metadata={"self_check": PASSING},
                            require_self_check=True) is True
    assert _status(conn, tid) == "done"
    run = kb.latest_run(conn, tid)
    assert run is not None and run.metadata is not None
    stored = run.metadata["self_check"]
    assert stored["verdict"] == "pass"
    assert stored["criteria"] == PASSING["criteria"]
    assert stored["card_fingerprint"] == sc.card_fingerprint(tid, "demo card", "do the thing")
    assert isinstance(stored["checked_at"], int)
    assert "completed" in [e["kind"] for e in _events(conn, tid)]


def test_fix_then_retry_completes(conn):
    """A refusal is recoverable: the worker repairs the record and completes."""
    tid = _ready_task(conn)
    with pytest.raises(kb.SelfCheckError):
        kb.complete_task(conn, tid, summary="done", metadata={"self_check": {"verdict": "fail",
                         "reason": "one criterion missing", "criteria": ["one"]}},
                         require_self_check=True)
    assert kb.complete_task(conn, tid, summary="done", metadata={"self_check": PASSING},
                            require_self_check=True) is True
    assert _status(conn, tid) == "done"


def test_review_approval_stays_exempt(conn):
    tid = _ready_task(conn)
    assert kb.request_review(conn, tid, summary="please look") is True
    assert kb.get_task(conn, tid).status == "review"
    assert kb.complete_task(conn, tid, require_self_check=True) is True
    assert _status(conn, tid) == "done"


def test_human_cli_path_needs_no_self_check(conn):
    tid = _ready_task(conn)
    assert kb.complete_task(conn, tid, summary="closed by the operator") is True
    assert _status(conn, tid) == "done"
    assert "self_check" not in (kb.latest_run(conn, tid).metadata or {})


# ---------------------------------------------------------------------------
# The self-check supplements PR acceptance, it never replaces it
# ---------------------------------------------------------------------------

def test_pr_acceptance_still_blocks_a_passing_self_check(conn):
    tid = _ready_task(conn, completion_contract="acme/widgets")
    assert kb.complete_task(conn, tid, summary="done", metadata={"self_check": PASSING},
                            require_self_check=True) is False
    assert _status(conn, tid) == "running"
    kinds = [e["kind"] for e in _events(conn, tid)]
    assert "pr_acceptance" in kinds
    assert "completed" not in kinds


# ---------------------------------------------------------------------------
# Validator rules
# ---------------------------------------------------------------------------

def test_normalize_accepts_the_documented_shape():
    assert sc.normalize(PASSING) == PASSING


@pytest.mark.parametrize("bad", [
    {"verdict": "PASSED", "reason": "long enough reason here", "criteria": ["one"]},
    {"verdict": "pass", "reason": "   short   ", "criteria": ["one"]},
    {"verdict": "pass", "reason": "long enough reason here", "criteria": ["ok", ""]},
    {"verdict": "pass", "reason": "long enough reason here", "criteria": ["x" * 301]},
    {"verdict": "pass", "reason": "long enough reason here",
     "criteria": [f"c{i}" for i in range(sc.MAX_CRITERIA + 1)]},
])
def test_normalize_rejects_unauditable_checks(bad):
    with pytest.raises(sc.SelfCheckInvalid):
        sc.normalize(bad)


def test_card_fingerprint_tracks_title_and_body():
    base = sc.card_fingerprint("t_1", "title", "body")
    assert base == sc.card_fingerprint("t_1", "title", "body")
    assert base != sc.card_fingerprint("t_1", "title", "body edited later")
    assert base != sc.card_fingerprint("t_2", "title", "body")

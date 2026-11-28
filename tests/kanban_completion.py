"""Completion payloads for Kanban tool tests.

``kanban_complete`` refuses a worker completion without ``metadata.self_check``
(see ``hermes_cli.kanban_self_check`` and
``tests/tools/test_kanban_self_check_tool.py``). These helpers keep tests that
are about something else — scope fencing, redaction, notify, parents — focused
on their own subject instead of restating the self-check shape.
"""

from __future__ import annotations

from typing import Any

_PASS_REASON = "re-read the card title and body; the deliverable covers every requirement"


def passing_self_check(
    reason: str = _PASS_REASON,
    criteria: tuple[str, ...] = ("card requirements verified",),
) -> dict[str, Any]:
    return {"verdict": "pass", "reason": reason, "criteria": list(criteria)}


def completion_metadata(**extra: Any) -> dict[str, Any]:
    """``metadata`` carrying a passing self-check plus the caller's own facts."""
    return {**extra, "self_check": passing_self_check()}

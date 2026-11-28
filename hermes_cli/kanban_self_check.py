"""Completion self-check: a worker grades its own work against the card.

``kanban_complete`` is the board's terminal boundary. The kernel can already
prove that *some* evidence exists (:class:`hermes_cli.kanban_db.EmptyCompletionError`)
and that a declared PR is green, but only the worker can say whether the
deliverable actually answers the card's title and body. ``metadata.self_check``
is that statement, and this module is its single validator:

.. code-block:: json

    {
      "verdict": "pass",
      "reason": "All four body requirements are implemented; the new gate runs "
                "before the PR acceptance check and 9 tests cover it.",
      "criteria": [
        "check runs before kanban_complete",
        "result recorded in metadata",
        "PR acceptance unchanged",
        "failing check cannot complete"
      ]
    }

Rules, all enforced by :func:`normalize`:

* ``verdict`` is ``"pass"`` or ``"fail"``. An agent that finds a gap reports
  ``"fail"`` with the missing piece in ``reason`` and keeps working instead of
  completing.
* A ``"fail"`` verdict is never accepted for completion.
* ``reason`` is the graded statement, not a status word: at least
  :data:`REASON_MIN_CHARS` characters, so ``"done"`` or ``"ok"`` is not a
  self-check.
* ``criteria`` names what was compared against the card: at least one entry,
  at most :data:`MAX_CRITERIA`, each a non-empty string up to
  :data:`CRITERION_MAX_CHARS` characters.

A passing check is stamped with ``card_fingerprint`` (task id + title + body)
and ``checked_at`` before it is stored, so the handoff record proves which card
revision the statement was written against and a later edit of the card body
does not silently inherit an old "pass".
"""
from __future__ import annotations

import hashlib

SELF_CHECK_KEY = "self_check"
VERDICTS = ("pass", "fail")
REASON_MIN_CHARS = 10
MAX_CRITERIA = 12
CRITERION_MAX_CHARS = 300


class SelfCheckInvalid(ValueError):
    """``metadata.self_check`` is malformed; the message names the broken rule."""


def card_fingerprint(task_id: str, title: str | None, body: str | None) -> str:
    """Stable 16-hex digest of the card revision a check was written against."""
    payload = "\x00".join((task_id or "", title or "", body or ""))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def normalize(raw: object) -> dict | None:
    """Validate a ``self_check`` value; ``None`` when it is absent.

    Raises :class:`SelfCheckInvalid` for a value that cannot be audited, so
    the caller can refuse the completion with a rule the worker can fix.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SelfCheckInvalid(
            "self_check must be an object like "
            '{"verdict": "pass", "reason": "...", "criteria": ["..."]}'
        )
    verdict = raw.get("verdict")
    if not isinstance(verdict, str) or verdict.strip().lower() not in VERDICTS:
        raise SelfCheckInvalid('self_check.verdict must be "pass" or "fail"')
    verdict = verdict.strip().lower()
    reason = raw.get("reason")
    if not isinstance(reason, str) or len(reason.strip()) < REASON_MIN_CHARS:
        raise SelfCheckInvalid(
            "self_check.reason must state in at least "
            f"{REASON_MIN_CHARS} characters what you compared against the card"
        )
    criteria = raw.get("criteria")
    if not isinstance(criteria, (list, tuple)) or not criteria:
        raise SelfCheckInvalid(
            "self_check.criteria must list the card requirements you verified "
            "(at least one entry)"
        )
    if len(criteria) > MAX_CRITERIA:
        raise SelfCheckInvalid(
            f"self_check.criteria may name at most {MAX_CRITERIA} requirements "
            f"(got {len(criteria)})"
        )
    cleaned: list[str] = []
    for item in criteria:
        if not isinstance(item, str) or not item.strip():
            raise SelfCheckInvalid(
                "every self_check.criteria entry must be a non-empty string "
                "naming one card requirement"
            )
        if len(item) > CRITERION_MAX_CHARS:
            raise SelfCheckInvalid(
                "a self_check.criteria entry may be at most "
                f"{CRITERION_MAX_CHARS} characters; name one requirement per entry"
            )
        cleaned.append(item.strip())
    return {"verdict": verdict, "reason": reason.strip(), "criteria": cleaned}


def stamp(check: dict, *, task_id: str, title: str | None, body: str | None,
          now: int) -> dict:
    """Return ``check`` bound to the card revision it was graded against."""
    return {
        **check,
        "card_fingerprint": card_fingerprint(task_id, title, body),
        "checked_at": int(now),
    }

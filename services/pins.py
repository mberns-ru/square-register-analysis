"""Pinned AI Analyst answers, saved with the business so they last and the whole team sees them.

Who may pin and unpin is decided by the database (row-level security); this checks input and turns refusals into
plain messages."""

from __future__ import annotations

from models.repositories import pins as repo

PAGES = ("Overview", "Items", "Refunds", "Seasonality", "Forecast", "Expenses", "Reports")


class PinError(Exception):
    pass


def _friendly(e: Exception) -> PinError:
    msg = str(getattr(e, "message", "") or e)
    if "row-level security" in msg or "permission denied" in msg:
        return PinError("You don't have permission to pin here (it needs the AI analyst switch).")
    if "pinned_insights" in msg and ("does not exist" in msg or "schema cache" in msg):
        return PinError("Pins can't be saved yet: the database needs the pinned_insights migration.")
    return PinError(msg or "Something went wrong. Please try again.")


def _call(fn, *args):
    try:
        return fn(*args)
    except PinError:
        raise
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e


def list_pins(client, business_id: str) -> list[dict]:
    return _call(repo.for_business, client, business_id)


def pin(client, business_id: str, page: str, question: str, answer_text: str, bars: list,
        tables_json: list[dict]) -> None:
    if page not in PAGES:
        raise PinError(f"Pins go on one of: {', '.join(PAGES)}.")
    if not question.strip():
        raise PinError("A pin needs the question it answers.")
    _call(repo.add, client, business_id, page, question.strip(), answer_text, bars, tables_json)


def unpin(client, pin_id: str) -> None:
    if not _call(repo.remove, client, pin_id):
        raise PinError("Only the person who pinned it, or someone who manages the team, can remove it.")

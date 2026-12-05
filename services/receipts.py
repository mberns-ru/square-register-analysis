"""Storing receipt files for expenses: checks, the per-business path, viewing links and removing unused files.

Who may store or view a business's receipts is decided by Storage's row-level security (members view; owners and
managers add and delete), the same as for expenses.
"""

from __future__ import annotations

import re
import uuid

import config
from models.repositories import receipts as repo

ALLOWED_TYPES = {"image/png", "image/jpeg", "image/webp", "application/pdf"}
LINK_SECONDS = 300


class ReceiptError(Exception):
    pass


def available(client) -> bool:
    """Storage is reachable through this client (not in local mode, nor with a database-only client)."""
    return hasattr(client, "storage")


def _safe_name(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "receipt").rsplit("/", 1)[-1]).strip("-.") or "receipt"
    return base[-80:]


def owns(business_id: str, path: str) -> bool:
    return bool(path) and path.startswith(f"{business_id}/") and ".." not in path


def store(client, business_id: str, name: str, data: bytes, content_type: str) -> str:
    """Save a receipt and return its path (<business_id>/<random>-<name>)."""
    limit = config.get_settings().max_receipt_mb
    if content_type not in ALLOWED_TYPES:
        raise ReceiptError("Receipts must be a PNG, JPEG or WebP image, or a PDF.")
    if len(data) > limit * 1024 * 1024:
        raise ReceiptError(f"Receipts are limited to {limit} MB.")
    if not data:
        raise ReceiptError("That file is empty.")
    path = f"{business_id}/{uuid.uuid4().hex[:12]}-{_safe_name(name)}"
    try:
        repo.upload(client, config.get_settings().receipts_bucket, path, data, content_type)
    except Exception as e:  # noqa: BLE001
        msg = str(getattr(e, "message", "") or e)
        if "row-level security" in msg or "Unauthorized" in msg or "403" in msg:
            raise ReceiptError("Only owners and managers can add receipts.") from e
        raise ReceiptError(f"Couldn't store the receipt: {msg}") from e
    return path


def view_url(client, business_id: str, path: str) -> str:
    """A link that opens the receipt for a few minutes."""
    if not owns(business_id, path):
        raise ReceiptError("That receipt doesn't belong to this business.")
    return repo.signed_url(client, config.get_settings().receipts_bucket, path, LINK_SECONDS)


def remove_unused(client, business_id: str, in_use: set[str]) -> list[str]:
    """Delete the business's stored receipts that no expense refers to any more. Returns what was removed."""
    bucket = config.get_settings().receipts_bucket
    unused = [p for p in repo.list_folder(client, bucket, business_id) if p not in in_use]
    repo.remove(client, bucket, unused)
    return unused

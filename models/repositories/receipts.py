"""Receipt files in Supabase Storage (bucket from settings; see supabase/migrations/20261204000000_receipts.sql)."""

from __future__ import annotations


def _bucket(client, bucket: str):
    return client.storage.from_(bucket)


def upload(client, bucket: str, path: str, data: bytes, content_type: str) -> None:
    _bucket(client, bucket).upload(path, data, {"content-type": content_type, "upsert": "false"})


def signed_url(client, bucket: str, path: str, seconds: int) -> str:
    res = _bucket(client, bucket).create_signed_url(path, seconds)
    if isinstance(res, dict):
        return res.get("signedUrl") or res.get("signedURL")
    return getattr(res, "signed_url", None) or getattr(res, "signedURL")


def list_folder(client, bucket: str, folder: str) -> list[str]:
    """Paths of the files directly in `folder`."""
    return [f"{folder}/{f['name']}" for f in _bucket(client, bucket).list(folder) or [] if f.get("name")]


def remove(client, bucket: str, paths: list[str]) -> None:
    if paths:
        _bucket(client, bucket).remove(paths)

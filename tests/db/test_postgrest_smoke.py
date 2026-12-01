"""PostgREST is wired like Supabase: JWT roles, row-level security, exposed schemas only."""

import pytest
from postgrest.exceptions import APIError

from tests.db.conftest import api_client, new_user


def test_signed_in_user_sees_only_their_business(postgrest_url, committed):
    a = new_user(committed, "Robin", "Smoke Cafe A")
    new_user(committed, "Sam", "Smoke Cafe B")
    assert api_client(postgrest_url, a).table("businesses").select("name").execute().data == [{"name": "Smoke Cafe A"}]


def test_signed_out_requests_are_denied(postgrest_url):
    with pytest.raises(APIError, match="permission denied"):
        api_client(postgrest_url, None).table("businesses").select("name").execute()


def test_raw_schema_is_not_exposed(postgrest_url, committed):
    with pytest.raises(APIError):
        api_client(postgrest_url, new_user(committed)).schema("raw").table("upload_batches").select("*").execute()

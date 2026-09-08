import json
from typing import Self
from urllib.error import URLError

import pytest

from cassian.dashboard.client import (
    CassianApiError,
    fetch_json,
    normalize_base_url,
)


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.payload = payload

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def test_normalize_base_url_removes_whitespace_and_trailing_slashes() -> None:
    assert normalize_base_url(" http://127.0.0.1:8000/// ") == "http://127.0.0.1:8000"


def test_fetch_json_builds_expected_api_url(monkeypatch) -> None:
    requested_urls: list[str] = []

    def fake_urlopen(request, timeout: float):
        requested_urls.append(request.full_url)
        assert timeout == 30.0
        return FakeResponse({"status": "ok"})

    monkeypatch.setattr("cassian.dashboard.client.urlopen", fake_urlopen)

    payload = fetch_json(
        base_url="http://127.0.0.1:8000/",
        path="/system/overview",
    )

    assert payload == {"status": "ok"}
    assert requested_urls == ["http://127.0.0.1:8000/system/overview"]


def test_fetch_json_wraps_connection_errors(monkeypatch) -> None:
    def fake_urlopen(request, timeout: float):
        raise URLError("connection refused")

    monkeypatch.setattr("cassian.dashboard.client.urlopen", fake_urlopen)

    with pytest.raises(CassianApiError, match="Could not reach"):
        fetch_json(
            base_url="http://127.0.0.1:8000",
            path="/jobs",
        )

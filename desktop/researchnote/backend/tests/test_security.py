from __future__ import annotations

import pytest

from backend.researchapp.security import (
    ADDITIONAL_BROWSER_ORIGIN_ENV,
    load_additional_browser_origin,
)


def test_additional_browser_origin_is_unset_by_default() -> None:
    assert load_additional_browser_origin({}) is None


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:43127",
        "http://localhost:43127",
        "http://[::1]:43127",
    ],
)
def test_additional_browser_origin_accepts_one_exact_loopback_http_origin(origin: str) -> None:
    assert load_additional_browser_origin({ADDITIONAL_BROWSER_ORIGIN_ENV: origin}) == origin


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "http://0.0.0.0:43127",
        "http://192.168.1.20:43127",
        "https://127.0.0.1:43127",
        "http://127.0.0.1",
        "http://127.0.0.1:80",
        "http://127.0.0.1:43127/",
        "http://user@127.0.0.1:43127",
        "http://127.0.0.1:43127,http://localhost:43127",
        " http://127.0.0.1:43127",
    ],
)
def test_additional_browser_origin_rejects_wildcards_non_loopback_and_non_origins(origin: str) -> None:
    with pytest.raises(RuntimeError):
        load_additional_browser_origin({ADDITIONAL_BROWSER_ORIGIN_ENV: origin})

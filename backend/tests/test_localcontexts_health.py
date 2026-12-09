"""The Local Contexts health check validates LC_API_KEY against the Hub."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from app.routes import localcontexts

HUB_GET = "app.routes.localcontexts.requests.get"
HEALTH_URL = "/api/v1/localcontexts/health"


@pytest.fixture(autouse=True)
def clear_key_check_cache():
    localcontexts._HEALTH_KEY_CHECK_CACHE.clear()
    yield
    localcontexts._HEALTH_KEY_CHECK_CACHE.clear()


@pytest.fixture
def lc_key(app, monkeypatch):
    monkeypatch.setitem(app.config, "LC_API_KEY", "test-lc-key")


def _hub_response(status_code, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    return resp


def test_missing_key_is_503_without_calling_hub(app, client, monkeypatch):
    monkeypatch.setitem(app.config, "LC_API_KEY", "")
    with patch(HUB_GET) as hub_get:
        r = client.get(HEALTH_URL)
    assert r.status_code == 503
    body = r.get_json()
    assert body["status"] == "degraded"
    assert body["api_key_configured"] is False
    assert body["api_key_status"] == "missing"
    hub_get.assert_not_called()


def test_valid_key_is_200(client, lc_key):
    with patch(HUB_GET, return_value=_hub_response(200)) as hub_get:
        r = client.get(HEALTH_URL)
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert body["api_key_status"] == "valid"
    assert "detail" not in body
    assert hub_get.call_args.kwargs["headers"]["x-api-key"] == "test-lc-key"


@pytest.mark.parametrize("hub_status", [401, 403])
def test_rejected_key_is_503_invalid(client, lc_key, hub_status):
    with patch(HUB_GET, return_value=_hub_response(hub_status, '{"detail":"Invalid API key."}')):
        r = client.get(HEALTH_URL)
    assert r.status_code == 503
    body = r.get_json()
    assert body["status"] == "degraded"
    assert body["api_key_status"] == "invalid"
    assert body["detail"] == f"Hub returned {hub_status}"


def test_hub_server_error_is_503_hub_error(client, lc_key):
    with patch(HUB_GET, return_value=_hub_response(500)):
        r = client.get(HEALTH_URL)
    assert r.status_code == 503
    assert r.get_json()["api_key_status"] == "hub_error"


def test_unreachable_hub_is_503_unreachable(client, lc_key):
    with patch(HUB_GET, side_effect=requests.exceptions.ConnectTimeout("boom")):
        r = client.get(HEALTH_URL)
    assert r.status_code == 503
    body = r.get_json()
    assert body["api_key_status"] == "unreachable"
    assert body["detail"] == "ConnectTimeout"


def test_result_is_cached_so_repeat_hits_do_not_call_hub(client, lc_key):
    with patch(HUB_GET, return_value=_hub_response(403)) as hub_get:
        assert client.get(HEALTH_URL).status_code == 503
        assert client.get(HEALTH_URL).status_code == 503
    assert hub_get.call_count == 1


def test_changed_key_bypasses_cache(app, client, lc_key, monkeypatch):
    with patch(HUB_GET, return_value=_hub_response(403)):
        assert client.get(HEALTH_URL).status_code == 503
    monkeypatch.setitem(app.config, "LC_API_KEY", "new-lc-key")
    with patch(HUB_GET, return_value=_hub_response(200)) as hub_get:
        assert client.get(HEALTH_URL).status_code == 200
    assert hub_get.call_count == 1

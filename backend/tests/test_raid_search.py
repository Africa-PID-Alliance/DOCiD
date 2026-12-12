"""
Add Project can find a RAiD by its title, or suggest RAiDs the DOCiD's creators
contribute to, through the public Federation API search (GET /raid/).
"""
import json
from urllib.parse import parse_qs, urlparse

import pytest
import responses

from app.routes import raid as raid_routes

FEDERATION = "https://api.raid.org/raid/"
PREPAYMENT_LINK = "https://raid.org/10.26259/0e59e9a5"
CAMERA_LINK = "https://raid.org/10.83062/8cbec614"
ORCID_A = "0000-0002-7923-6379"
ORCID_B = "0000-0002-1825-0097"


def _record(link, title, description="", start_date=None, title_type=None):
    return {
        "identifier": {"id": link},
        "title": [{"text": title, **({"type": {"id": title_type}} if title_type else {})}],
        "description": [{"text": description}],
        "date": {"startDate": start_date} if start_date else {},
    }


PREPAYMENT = _record(PREPAYMENT_LINK,
                     "Researching the lived experience of First Nations Peoples on prepayment meters",
                     "Energy security and consumer rights", "2024-10-24")
# Matches "meters" only in its description, so it must rank below PREPAYMENT.
CAMERA = _record(CAMERA_LINK, "WildObs Camera Trap Data Package",
                 "Cameras placed 500 meters apart", "2023-01-01")


@pytest.fixture(autouse=True)
def federation_url(monkeypatch):
    monkeypatch.setitem(raid_routes.RAID_CONFIG, "LOOKUP_URL", FEDERATION)


def _sent_params(call_or_request):
    request = getattr(call_or_request, "request", call_or_request)
    return {key: values[0] for key, values in parse_qs(urlparse(request.url).query).items()}


# --- Title search ------------------------------------------------------------------

@responses.activate
def test_title_search_puts_title_matches_above_description_matches(client):
    # RAiD returns them unranked: the description-only match comes first.
    responses.add(responses.GET, FEDERATION, json={"raids": [CAMERA, PREPAYMENT], "totalCount": 2})

    response = client.get("/api/v1/raid/search", query_string={"q": "prepayment meters"})

    assert response.status_code == 200
    body = response.get_json()
    assert [r["raid_id"] for r in body["results"]] == ["10.26259/0e59e9a5", "10.83062/8cbec614"]
    assert body["total"] == 2
    first = body["results"][0]
    assert first["link"] == PREPAYMENT_LINK
    assert first["title"].endswith("prepayment meters")
    assert first["description"] == "Energy security and consumer rights"
    assert first["start_date"] == "2024-10-24"
    assert _sent_params(responses.calls[0]) == {"q": "prepayment meters", "limit": "100"}
    assert "Authorization" not in responses.calls[0].request.headers


@responses.activate
def test_title_search_also_asks_for_the_exact_phrase_when_matches_overflow_a_page(client):
    unrelated = [_record(f"https://raid.org/10.1/x{i}", f"Lived {i}") for i in range(100)]
    responses.add(responses.GET, FEDERATION, json={"raids": unrelated, "totalCount": 141})
    responses.add(responses.GET, FEDERATION, json={"raids": [PREPAYMENT], "totalCount": 1})

    response = client.get("/api/v1/raid/search", query_string={"q": "lived  experience"})

    assert response.status_code == 200
    assert _sent_params(responses.calls[1])["q"] == '"lived experience"'
    body = response.get_json()
    assert body["results"][0]["link"] == PREPAYMENT_LINK
    assert len(body["results"]) == 10
    assert body["total"] == 141


@responses.activate
def test_title_search_prefers_the_current_primary_title(client):
    record = {
        "identifier": {"id": PREPAYMENT_LINK},
        "title": [
            {"text": "PPM", "type": {"id": "https://vocabulary.raid.org/title.type.schema/157"}},
            {"text": "Old name", "type": {"id": raid_routes.PRIMARY_TITLE_TYPE}, "endDate": "2024-01-01"},
            {"text": "Prepayment meters study", "type": {"id": raid_routes.PRIMARY_TITLE_TYPE}},
        ],
    }
    responses.add(responses.GET, FEDERATION, json={"raids": [record], "totalCount": 1})

    response = client.get("/api/v1/raid/search", query_string={"q": "prepayment"})

    assert response.get_json()["results"][0]["title"] == "Prepayment meters study"


def test_title_search_needs_three_characters(client):
    response = client.get("/api/v1/raid/search", query_string={"q": " ab "})

    assert response.status_code == 400
    assert "at least 3" in response.get_json()["error"]


@responses.activate
def test_title_search_passes_on_raids_reason_for_rejecting_the_query(client):
    responses.add(responses.GET, FEDERATION, status=400, json={"message": "Unbalanced double quote in q"})

    response = client.get("/api/v1/raid/search", query_string={"q": '"prepayment'})

    assert response.status_code == 400
    assert response.get_json()["error"] == "Unbalanced double quote in q"


@responses.activate
def test_title_search_reports_an_outage_as_bad_gateway(client):
    responses.add(responses.GET, FEDERATION, status=503, body="down")

    response = client.get("/api/v1/raid/search", query_string={"q": "prepayment"})

    assert response.status_code == 502


# --- Creator ORCID suggestions -----------------------------------------------------

@responses.activate
def test_contributor_suggestions_put_raids_shared_by_more_creators_first(client):
    def by_orcid(request):
        orcid = _sent_params(request)["orcid"]
        raids = {ORCID_A: [CAMERA, PREPAYMENT], ORCID_B: [PREPAYMENT]}[orcid]
        return 200, {}, json.dumps({"raids": raids, "totalCount": len(raids)})

    responses.add_callback(responses.GET, FEDERATION, callback=by_orcid, content_type="application/json")

    response = client.get("/api/v1/raid/by-contributor", query_string=[
        ("orcid", ORCID_A),
        ("orcid", f"https://orcid.org/{ORCID_B}"),
        ("orcid", ORCID_A.lower()),  # duplicate, asked once
        ("orcid", "not-an-orcid"),   # ignored
    ])

    assert response.status_code == 200
    body = response.get_json()
    assert len(responses.calls) == 2
    assert [r["link"] for r in body["results"]] == [PREPAYMENT_LINK, CAMERA_LINK]
    assert sorted(body["results"][0]["matched_orcids"]) == sorted([ORCID_A, ORCID_B])
    assert body["results"][1]["matched_orcids"] == [ORCID_A]
    assert body["partial"] is False


@responses.activate
def test_contributor_suggestions_still_answer_when_one_orcid_lookup_fails(client):
    def by_orcid(request):
        if _sent_params(request)["orcid"] == ORCID_B:
            return 503, {}, "down"
        return 200, {}, json.dumps({"raids": [PREPAYMENT], "totalCount": 1})

    responses.add_callback(responses.GET, FEDERATION, callback=by_orcid, content_type="application/json")

    response = client.get("/api/v1/raid/by-contributor", query_string=[("orcid", ORCID_A), ("orcid", ORCID_B)])

    assert response.status_code == 200
    assert [r["link"] for r in response.get_json()["results"]] == [PREPAYMENT_LINK]
    assert response.get_json()["partial"] is True


@responses.activate
def test_contributor_suggestions_report_a_full_outage(client):
    responses.add(responses.GET, FEDERATION, status=500, json={"message": "Ingest unavailable"})

    response = client.get("/api/v1/raid/by-contributor", query_string={"orcid": ORCID_A})

    assert response.status_code == 502
    assert response.get_json()["error"] == "Ingest unavailable"


def test_contributor_suggestions_need_a_valid_orcid(client):
    response = client.get("/api/v1/raid/by-contributor", query_string={"orcid": "Achieng Wanjiru"})

    assert response.status_code == 400

"""
RAiD lookups go to the public Federation API without a token, and every path
that saves a project stores the raid.org link, not the bare ID.
"""
import pytest
import responses
from flask_jwt_extended import create_access_token

from app import db
from app.models import PublicationProjects, Publications, ResourceTypes, UserAccount
from app.routes import raid as raid_routes
from config import Config

FEDERATION = "https://api.raid.org/raid/"
RAID_ID = "10.26259/0e59e9a5"
RAID_LINK = "https://raid.org/10.26259/0e59e9a5"
RAID_RECORD = {
    "identifier": {"id": RAID_LINK},
    "title": [{"text": "Researching the lived experience of First Nations Peoples on prepayment meters"}],
    "description": [{"text": "Our project will build upon these previous research studies"}],
}


@pytest.fixture(autouse=True)
def production_raid_settings(monkeypatch):
    monkeypatch.setitem(raid_routes.RAID_CONFIG, "LOOKUP_URL", FEDERATION)
    monkeypatch.setattr(Config, "RAID_LINK_BASE_URL", "https://raid.org/")


# --- Lookup ------------------------------------------------------------------------

@pytest.mark.parametrize("entered", [RAID_ID, RAID_LINK, f"{RAID_LINK}/"])
@responses.activate
def test_lookup_reads_the_federation_api_without_a_token(client, entered):
    responses.add(responses.GET, f"{FEDERATION}{RAID_ID}", json=RAID_RECORD, status=200)

    response = client.get("/api/v1/raid/get-raid", query_string={"raid_url": entered})

    assert response.status_code == 200
    assert response.get_json()["title"][0]["text"].startswith("Researching the lived experience")
    # One call, to the Federation API, with no Authorization header: no token fetch.
    assert len(responses.calls) == 1
    assert "Authorization" not in responses.calls[0].request.headers


@responses.activate
def test_lookup_of_a_missing_raid_says_why(client):
    responses.add(responses.GET, f"{FEDERATION}10.26259/zzzz0000", status=404,
                  json={"error": "Not found", "message": "No open-access RAiD 10.26259/zzzz0000 in the federated dataset."})

    response = client.get("/api/v1/raid/get-raid", query_string={"raid_url": "10.26259/zzzz0000"})

    assert response.status_code == 404
    assert "10.26259/zzzz0000 was not found" in response.get_json()["error"]
    assert "up to a day" in response.get_json()["error"]


@responses.activate
def test_lookup_reports_a_federation_outage_as_bad_gateway(client):
    responses.add(responses.GET, f"{FEDERATION}{RAID_ID}", status=500, json={"message": "Ingest unavailable"})

    response = client.get("/api/v1/raid/get-raid", query_string={"raid_url": RAID_ID})

    assert response.status_code == 502
    assert response.get_json()["error"] == "Ingest unavailable"


def test_lookup_rejects_text_that_is_not_a_raid(client):
    response = client.get("/api/v1/raid/get-raid", query_string={"raid_url": "not a raid"})
    assert response.status_code == 400


# --- Saving projects from the edit page ---------------------------------------------

def _owner_and_publication():
    owner = UserAccount(user_name="raid-editor", full_name="Raid Editor", email="raid-editor@example.test",
                        type="email", role="user", password="unused")
    resource_type = ResourceTypes(resource_type="dataset")
    db.session.add_all([owner, resource_type])
    db.session.flush()
    publication = Publications(user_id=owner.user_id, document_docid="20.500.14351/raidedit0001",
                               document_title="RAiD edit test", document_description="fixture",
                               resource_type_id=resource_type.id)
    db.session.add(publication)
    db.session.commit()
    headers = {"Authorization": f"Bearer {create_access_token(identity=str(owner.user_id))}"}
    return publication, headers


def _add_project(publication, identifier):
    project = PublicationProjects(publication_id=publication.id, title="Prepayment meters", description="d",
                                  raid_id=RAID_ID, identifier=identifier, identifier_type="raid")
    db.session.add(project)
    db.session.commit()
    return project


def _stored(project_id):
    db.session.expire_all()
    project = db.session.get(PublicationProjects, project_id)
    return project.raid_id, project.identifier, project.identifier_type


def test_adding_a_project_in_edit_stores_the_link(client):
    publication, headers = _owner_and_publication()
    # What the edit page sends: the bare ID as both raid_id and identifier.
    payload = {"title": "Prepayment meters", "description": "d",
               "raid_id": RAID_ID, "identifier": RAID_ID, "identifier_type": "raid"}

    response = client.post(f"/api/v1/publications/{publication.id}/projects", json=payload, headers=headers)

    assert response.status_code == 201, response.get_json()
    assert _stored(response.get_json()["id"]) == (RAID_ID, RAID_LINK, "raid")


def test_editing_a_projects_title_keeps_its_link(client):
    publication, headers = _owner_and_publication()
    project = _add_project(publication, RAID_LINK)
    payload = {"title": "Prepayment meters (renamed)", "description": "d",
               "raid_id": RAID_ID, "identifier": RAID_ID, "identifier_type": "raid"}

    response = client.put(f"/api/v1/publications/{publication.id}/projects/{project.id}",
                          json=payload, headers=headers)

    assert response.status_code == 200
    assert response.get_json()["changes"] == ["title"]
    assert _stored(project.id) == (RAID_ID, RAID_LINK, "raid")


def test_saving_a_project_repairs_a_bare_id_link(client):
    publication, headers = _owner_and_publication()
    project = _add_project(publication, RAID_ID)
    payload = {"title": "Prepayment meters", "description": "d",
               "raid_id": RAID_ID, "identifier": RAID_ID, "identifier_type": "raid"}

    client.put(f"/api/v1/publications/{publication.id}/projects/{project.id}", json=payload, headers=headers)

    assert _stored(project.id) == (RAID_ID, RAID_LINK, "raid")


def test_removing_a_projects_raid_clears_its_link(client):
    publication, headers = _owner_and_publication()
    project = _add_project(publication, RAID_LINK)
    payload = {"title": "Prepayment meters", "description": "d",
               "raid_id": None, "identifier": None, "identifier_type": None}

    client.put(f"/api/v1/publications/{publication.id}/projects/{project.id}", json=payload, headers=headers)

    assert _stored(project.id) == (None, None, None)

"""
Where a DOCiD's physical facility is (publication_locations).

A "Physical Facility" DOCiD must have a location: a facility type plus
coordinates and/or an address. Other resource types may have one.
"""

import json
from decimal import Decimal
from unittest.mock import patch

import pytest
from flask_jwt_extended import create_access_token

from app import db
from app.models import (
    PublicationAuditTrail, PublicationLocation, Publications, ResourceTypes, UserAccount,
)
from app.utils.locations import FACILITY_TYPES, parse_location_values

PUBLISH = "/api/v1/publications/publish"

KENYA_CULTURAL_CENTRE = {
    "facility_type": "cultural_heritage_centre",
    "latitude": "-1.2833",
    "longitude": "36.8167",
    "street_address": "Harry Thuku Road",
    "locality": "Nairobi",
    "country": "Kenya",
    "web_address": "https://www.kenyaculturalcentre.go.ke/",
    "public_access": "true",
}


def _make_user(name):
    user = UserAccount(user_name=name, full_name=name.title(), email=f"{name}@example.test",
                       type="email", role="user", password="unused")
    db.session.add(user)
    db.session.commit()
    return user.user_id, {"Authorization": f"Bearer {create_access_token(identity=str(user.user_id))}"}


def _resource_type(name):
    resource_type = ResourceTypes.query.filter_by(resource_type=name).first()
    if resource_type is None:
        resource_type = ResourceTypes(resource_type=name)
        db.session.add(resource_type)
        db.session.commit()
    return resource_type.id


def _form(docid, resource_type="Physical Facility", location=None, title="Kenya Cultural Centre"):
    form = {
        "documentDocid": docid,
        "documentTitle": title,
        "documentDescription": "Cultural heritage centre in Nairobi",
        "resourceType": str(_resource_type(resource_type)),
    }
    if location is not None:
        form.update({f"location[{field}]": value for field, value in location.items()})
    return form


def _make_publication(owner_id, docid, resource_type="Physical Facility", location=None):
    publication = Publications(user_id=owner_id, document_docid=docid, document_title=docid,
                               document_description="fixture", resource_type_id=_resource_type(resource_type))
    if location:
        publication.location = PublicationLocation(**parse_location_values(location))
    db.session.add(publication)
    db.session.commit()
    return publication


# --- Validation ---------------------------------------------------------------------

def test_a_point_and_an_address_are_stored_as_given():
    values = parse_location_values(KENYA_CULTURAL_CENTRE)
    assert values["facility_type"] == "cultural_heritage_centre"
    assert (values["latitude"], values["longitude"]) == (Decimal("-1.283300"), Decimal("36.816700"))
    assert (values["street_address"], values["locality"], values["country"]) == (
        "Harry Thuku Road", "Nairobi", "Kenya")
    assert values["public_access"] is True


def test_an_address_alone_or_a_point_alone_is_enough():
    assert parse_location_values({"facility_type": "museum", "locality": "Nairobi"})["latitude"] is None
    point = parse_location_values({"facility_type": "museum", "latitude": "48.858370", "longitude": "2.294481"})
    assert point["street_address"] is None


def test_coordinates_keep_six_decimals():
    values = parse_location_values({"facility_type": "landmark", "latitude": "48.85837009", "longitude": "2.2944813"})
    assert (values["latitude"], values["longitude"]) == (Decimal("48.858370"), Decimal("2.294481"))


def test_an_all_blank_location_is_no_location():
    assert parse_location_values({"facility_type": "", "latitude": " ", "locality": "undefined"}) is None


@pytest.mark.parametrize("change, message", [
    ({"facility_type": None}, "facility_type is required"),
    ({"facility_type": "castle"}, "unknown facility_type 'castle'"),
    ({"longitude": None}, "latitude and longitude must be given together"),
    ({"latitude": "91"}, "latitude must be between -90 and 90"),
    ({"longitude": "-180.5"}, "longitude must be between -180 and 180"),
    ({"latitude": "north"}, "latitude must be a number"),
    ({"latitude": "NaN"}, "latitude must be between"),
    ({"web_address": "www.kenyaculturalcentre.go.ke"}, "web_address must be an http"),
    ({"public_access": "sometimes"}, "public_access must be true or false"),
    ({"postal_code": "0" * 33}, "postal_code must be at most 32"),
    ({"latitude": None, "longitude": None, "street_address": None, "locality": None},
     "give coordinates (latitude and longitude) or an address"),
])
def test_invalid_locations_are_rejected(change, message):
    with pytest.raises(ValueError, match=message.replace("(", r"\(").replace(")", r"\)")):
        parse_location_values({**KENYA_CULTURAL_CENTRE, **change})


def test_facility_type_list_matches_what_the_api_accepts(client):
    body = client.get("/api/v1/publications/get-list-facility-types").get_json()
    assert [item["code"] for item in body] == [code for code, _ in FACILITY_TYPES]
    assert {"code": "swimming_pool", "label": "Swimming pool"} in body


# --- /publish ---------------------------------------------------------------------------

def test_publish_saves_a_physical_facilitys_location(client):
    _, headers = _make_user("loc-publish")
    response = client.post(PUBLISH, data=_form("20.500.14351/loc0001", location=KENYA_CULTURAL_CENTRE),
                           headers=headers)
    assert response.status_code == 200, response.get_json()

    detail = client.get(f"/api/v1/publications/get-publication/{response.get_json()['publication_id']}").get_json()
    assert detail["location"] == {
        "facility_type": "cultural_heritage_centre",
        "facility_type_label": "Cultural heritage centre",
        "source_facility_type": None,
        "latitude": -1.2833,
        "longitude": 36.8167,
        "street_address": "Harry Thuku Road",
        "locality": "Nairobi",
        "region": None,
        "postal_code": None,
        "country": "Kenya",
        "web_address": "https://www.kenyaculturalcentre.go.ke/",
        "public_access": True,
    }


def test_a_physical_facility_without_a_location_is_refused(client):
    _, headers = _make_user("loc-missing")
    for location in (None, {"facility_type": "", "latitude": ""}):
        response = client.post(PUBLISH, data=_form("20.500.14351/loc0002", location=location), headers=headers)
        assert response.status_code == 400
        assert "a Physical Facility needs a location" in response.get_json()["message"]
    assert Publications.query.count() == 0


def test_an_invalid_location_creates_nothing(client):
    _, headers = _make_user("loc-invalid")
    response = client.post(PUBLISH, headers=headers, data=_form(
        "20.500.14351/loc0003", location={**KENYA_CULTURAL_CENTRE, "latitude": "-100"}))
    assert response.status_code == 400
    assert response.get_json()["message"] == "Location: latitude must be between -90 and 90"
    assert Publications.query.count() == 0


def test_other_resource_types_may_have_a_location_or_not(client):
    _, headers = _make_user("loc-other")
    response = client.post(PUBLISH, data=_form("20.500.14351/loc0004", resource_type="Article"), headers=headers)
    assert response.status_code == 200, response.get_json()
    detail = client.get(f"/api/v1/publications/get-publication/{response.get_json()['publication_id']}").get_json()
    assert detail["location"] is None

    response = client.post(PUBLISH, headers=headers, data=_form(
        "20.500.14351/loc0005", resource_type="Cultural Heritage", location={"facility_type": "heritage_site",
                                                                             "locality": "Lamu"}))
    assert response.status_code == 200, response.get_json()
    assert db.session.get(Publications, response.get_json()["publication_id"]).location.locality == "Lamu"


def test_the_xml_view_nests_the_location(client):
    owner_id, _ = _make_user("loc-xml")
    publication = _make_publication(owner_id, "20.500.14351/loc0006", location=KENYA_CULTURAL_CENTRE)
    response = client.get(f"/api/v1/publications/get-publication/{publication.id}?type=xml")
    body = response.get_data(as_text=True)
    assert "<location><facility_type>cultural_heritage_centre</facility_type>" in body
    assert "<region />" in body


# --- /version -------------------------------------------------------------------------------

def test_a_version_needs_its_own_location(client):
    owner_id, headers = _make_user("loc-version")
    parent = _make_publication(owner_id, "20.500.14351/loc0007", location=KENYA_CULTURAL_CENTRE)
    form = {"parentId": str(parent.id), **_form("20.500.14351/loc0008")}

    response = client.post("/api/v1/publications/version", data=form, headers=headers)
    assert response.status_code == 400
    assert "a Physical Facility needs a location" in response.get_json()["message"]

    form.update({"location[facility_type]": "cultural_heritage_centre", "location[locality]": "Nairobi"})
    response = client.post("/api/v1/publications/version", data=form, headers=headers)
    assert response.status_code == 200, response.get_json()
    version = db.session.get(Publications, response.get_json()["publication_id"])
    assert (version.location.locality, version.location.latitude) == ("Nairobi", None)


# --- /update-publication -----------------------------------------------------------------------

def _update(client, publication_id, headers, form):
    return client.put(f"/api/v1/publications/update-publication/{publication_id}", data=form, headers=headers)


def test_an_edit_replaces_the_location_and_audits_it(client):
    owner_id, headers = _make_user("loc-edit")
    publication = _make_publication(owner_id, "20.500.14351/loc0009", location=KENYA_CULTURAL_CENTRE)

    form = {f"location[{field}]": value for field, value in KENYA_CULTURAL_CENTRE.items()}
    form.update({"location[latitude]": "-1.2841", "location[web_address]": ""})
    response = _update(client, publication.id, headers, form)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["changes_count"] == 1

    location = db.session.get(Publications, publication.id).location
    assert (location.latitude, location.web_address) == (Decimal("-1.284100"), None)
    audit = PublicationAuditTrail.query.filter_by(publication_id=publication.id, field_name="location").one()
    assert json.loads(audit.old_value)["latitude"] == -1.2833
    assert json.loads(audit.new_value)["latitude"] == -1.2841


def test_an_edit_without_a_location_block_keeps_it(client):
    owner_id, headers = _make_user("loc-keep")
    publication = _make_publication(owner_id, "20.500.14351/loc0010", location=KENYA_CULTURAL_CENTRE)
    response = _update(client, publication.id, headers, {"documentTitle": "Kenya National Theatre"})
    assert response.status_code == 200, response.get_json()
    assert db.session.get(Publications, publication.id).location.locality == "Nairobi"


def test_a_blank_block_removes_an_optional_location_but_not_a_required_one(client):
    owner_id, headers = _make_user("loc-remove")
    blank = {"location[facility_type]": "", "location[locality]": ""}

    optional = _make_publication(owner_id, "20.500.14351/loc0011", resource_type="Cultural Heritage",
                                 location=KENYA_CULTURAL_CENTRE)
    assert _update(client, optional.id, headers, blank).status_code == 200
    assert db.session.get(Publications, optional.id).location is None
    assert PublicationLocation.query.count() == 0

    required = _make_publication(owner_id, "20.500.14351/loc0012", location=KENYA_CULTURAL_CENTRE)
    response = _update(client, required.id, headers, {"documentTitle": "Renamed", **blank})
    assert response.status_code == 400
    db.session.expire_all()
    kept = db.session.get(Publications, required.id)
    assert (kept.document_title, kept.location.locality) == ("20.500.14351/loc0012", "Nairobi")


def test_switching_to_physical_facility_needs_a_location(client):
    owner_id, headers = _make_user("loc-switch")
    publication = _make_publication(owner_id, "20.500.14351/loc0013", resource_type="Article")
    physical_facility = str(_resource_type("Physical Facility"))

    response = _update(client, publication.id, headers, {"resourceType": physical_facility})
    assert response.status_code == 400
    db.session.expire_all()
    assert db.session.get(Publications, publication.id).resource_type.resource_type == "Article"

    response = _update(client, publication.id, headers, {
        "resourceType": physical_facility, "location[facility_type]": "swimming_pool",
        "location[latitude]": "50.356", "location[longitude]": "7.598"})
    assert response.status_code == 200, response.get_json()
    assert db.session.get(Publications, publication.id).location.facility_type == "swimming_pool"


def test_an_invalid_edit_changes_nothing(client):
    owner_id, headers = _make_user("loc-bad-edit")
    publication = _make_publication(owner_id, "20.500.14351/loc0014", location=KENYA_CULTURAL_CENTRE)
    response = _update(client, publication.id, headers, {
        "documentTitle": "Renamed", "location[facility_type]": "castle", "location[locality]": "Nairobi"})
    assert response.status_code == 400
    assert response.get_json()["message"] == "Location: unknown facility_type 'castle'"
    db.session.expire_all()
    assert db.session.get(Publications, publication.id).document_title == "20.500.14351/loc0014"


# --- Cordra ------------------------------------------------------------------------------------

def test_cordra_gets_the_location_only_when_there_is_one():
    import push_to_cordra

    owner_id, _ = _make_user("loc-cordra")
    with_location = _make_publication(owner_id, "20.500.14351/loc0015", location=KENYA_CULTURAL_CENTRE)
    without = _make_publication(owner_id, "20.500.14351/loc0016", resource_type="Article")

    with patch.object(push_to_cordra, "update_object", return_value={}) as update_object, \
            patch.object(push_to_cordra, "build_openalex_external_metadata", return_value=(None, [])):
        push_to_cordra.push_publication_to_cordra(with_location)
        push_to_cordra.push_publication_to_cordra(without)

    located = update_object.call_args_list[0].args[1]["attributes"]["content"]
    assert located["location"]["geoLocationPoint"] == {"pointLatitude": -1.2833, "pointLongitude": 36.8167}
    assert located["location"]["facilityType"] == "cultural_heritage_centre"
    assert located["location"]["address"]["streetAddress"] == "Harry Thuku Road"
    assert "location" not in update_object.call_args_list[1].args[1]["attributes"]["content"]

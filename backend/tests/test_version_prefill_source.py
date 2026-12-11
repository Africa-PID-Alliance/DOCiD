"""
The new-version page pre-fills its form from GET /get-publication/<id>.
It reads these four groups by these names, and copies the funder's ROR from
`identifier`, so the response must keep them.
"""
from app import db
from app.models import (
    FunderTypes, PublicationCreators, PublicationFunders, PublicationOrganization,
    PublicationProjects, Publications, ResourceTypes, UserAccount,
)


def _parent_publication():
    owner = UserAccount(user_name="version-parent", full_name="Version Parent", email="version-parent@example.test",
                        type="email", role="user", password="unused")
    resource_type = ResourceTypes(resource_type="dataset")
    funder_type = FunderTypes(funder_type_name="Government")
    db.session.add_all([owner, resource_type, funder_type])
    db.session.flush()
    publication = Publications(user_id=owner.user_id, document_docid="20.500.14351/versionparent1",
                               document_title="Parent", document_description="fixture",
                               resource_type_id=resource_type.id)
    db.session.add(publication)
    db.session.flush()
    db.session.add_all([
        PublicationCreators(publication_id=publication.id, family_name="Wanjiru", given_name="Achieng",
                            identifier="https://orcid.org/0000-0002-1825-0097", identifier_type="orcid",
                            role_id="1"),
        PublicationOrganization(publication_id=publication.id, name="University of Nairobi", type="education",
                                country="Kenya", identifier="https://ror.org/02y9nww90", identifier_type="ror"),
        PublicationFunders(publication_id=publication.id, name="National Research Fund", type="1",
                           funder_type_id=funder_type.id, country="Kenya",
                           identifier="https://ror.org/01ej9dk98", identifier_type="ror"),
        PublicationProjects(publication_id=publication.id, title="Prepayment meters", description="d",
                            raid_id="10.26259/0e59e9a5", identifier="https://raid.org/10.26259/0e59e9a5",
                            identifier_type="raid"),
    ])
    db.session.commit()
    return publication


def test_get_publication_returns_every_group_the_version_page_copies(client):
    publication = _parent_publication()

    response = client.get(f"/api/v1/publications/get-publication/{publication.id}")

    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert [c["role"] for c in data["publication_creators"]] == ["1"]
    assert [o["identifier"] for o in data["publication_organizations"]] == ["https://ror.org/02y9nww90"]
    assert [(f["identifier"], f["identifier_type"]) for f in data["publication_funders"]] == [
        ("https://ror.org/01ej9dk98", "ror")]
    assert [p["identifier"] for p in data["publication_projects"]] == ["https://raid.org/10.26259/0e59e9a5"]

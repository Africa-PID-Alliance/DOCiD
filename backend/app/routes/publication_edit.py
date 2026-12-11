"""
Publication Edit Routes — per-entity CRUD endpoints for editing a DOCiD
without re-minting the top-level Cordra handle.

Security model:
- JWT-authenticated only (Flask-JWT-Extended). Caller identity comes from
  the signed token, NOT from any request body field. user_id in the body
  is ignored.
- Only the owner (publication.user_id == JWT identity) can edit.
- Top-level document_docid handle NEVER changes or re-mints.
- NEW files and documents mint their own Cordra child handles.
- All mutations logged to PublicationAuditTrail.

Upload constraints:
- Max 25 MB per file.
- Extension allowlist (no scripts/executables).
- Cordra handle is minted BEFORE the file is persisted, so a Cordra failure
  does not leave an orphan file on disk.
- DELETE removes the on-disk file if it lives under our uploads dir.
"""
import logging
import os
import re
import uuid
from datetime import datetime
from urllib.parse import quote as url_quote, urlparse

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required, get_jwt_identity
from werkzeug.utils import secure_filename
from app.utils_checksum import checksum_fields_for_upload, external_checksum_fields

from app import db
from app.models import (
    Publications,
    PublicationCreators,
    PublicationOrganization,
    PublicationFunders,
    PublicationProjects,
    PublicationFiles,
    PublicationDocuments,
    PublicationAuditTrail,
    CreatorsRoles,
    FunderTypes,
    NationalIdResearcher,
)
from app.service_identifiers import IdentifierService
from app.utils.licenses import (
    RIGHTS_DECLARATION_REQUIRED_MESSAGE, is_blank_input, is_rights_declared,
    license_summary, resolve_license_input, rights_declaration_record,
)
from app.utils.publication_dates import parse_publication_date_input, publication_date_of
from app.utils.raid_links import build_raid_link

logger = logging.getLogger(__name__)

edit_bp = Blueprint('publication_edit', __name__, url_prefix='/api/v1/publications')

UPLOAD_DIR = 'uploads'
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB

# Local copy of `app.routes.publications.coerce_real_doi` and its `_REAL_DOI_RE`
# regex, kept here to avoid a cross-blueprint import. Accepts a CrossRef /
# DataCite DOI (`10.xxxx/...`); strips a `https://doi.org/` /
# `http://dx.doi.org/` prefix; rejects DOCiD Handles (`20.500.14351/...`) and
# any other non-DOI string. Returns the bare-DOI form or None.
_REAL_DOI_RE = re.compile(r'^10\.\d+/.+')


def _coerce_real_doi(raw):
    if not raw or not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    bare = re.sub(r'^https?://(dx\.)?doi\.org/', '', stripped, flags=re.IGNORECASE)
    if _REAL_DOI_RE.match(bare):
        return bare
    return None

# Extensions we refuse outright (scripts, executables, web content that nginx might serve).
BLOCKED_EXTENSIONS = {
    '.exe', '.bat', '.cmd', '.com', '.sh', '.bash', '.ps1',
    '.php', '.php3', '.php4', '.php5', '.phtml',
    '.html', '.htm', '.shtml', '.xhtml',
    '.js', '.mjs', '.jsp', '.asp', '.aspx',
    '.py', '.rb', '.pl', '.cgi',
}


# ---------- helpers ----------

def _current_user_id():
    """Return the JWT identity as an int, or None."""
    try:
        identity = get_jwt_identity()
        return int(identity) if identity is not None else None
    except (ValueError, TypeError):
        return None


def _authorize(publication_id):
    """Return (publication, user_id, None) on success or (None, None, error_response) on failure."""
    user_id = _current_user_id()
    if user_id is None:
        return None, None, (jsonify({'error': 'Authentication required'}), 401)
    publication = Publications.query.filter_by(id=publication_id).first()
    if not publication:
        return None, user_id, (jsonify({'error': 'Publication not found'}), 404)
    if publication.user_id != user_id:
        return None, user_id, (jsonify({'error': 'Access denied: you do not own this publication'}), 403)
    return publication, user_id, None


def _audit(publication_id, user_id, action, field_name=None, old_value=None, new_value=None):
    """Write an audit trail row."""
    PublicationAuditTrail.log_change(
        publication_id=publication_id,
        user_id=user_id,
        action=action,
        field_name=field_name,
        old_value=str(old_value) if old_value is not None else None,
        new_value=str(new_value) if new_value is not None else None,
        ip_address=request.environ.get('HTTP_X_REAL_IP', request.remote_addr),
        user_agent=request.headers.get('User-Agent', ''),
    )


def _validate_upload(file_storage):
    """Return None if the upload is acceptable, or an error string."""
    if not file_storage or not file_storage.filename:
        return 'filename is empty'
    ext = os.path.splitext(file_storage.filename)[1].lower()
    if ext in BLOCKED_EXTENSIONS:
        return f'file type {ext} is not allowed'
    # Size: seek-based measurement. FileStorage wraps a SpooledTemporaryFile.
    try:
        file_storage.stream.seek(0, os.SEEK_END)
        size = file_storage.stream.tell()
        file_storage.stream.seek(0)
    except Exception:
        return None  # size unknown, let it through (rare)
    if size > MAX_UPLOAD_BYTES:
        return f'file too large ({size} bytes; max {MAX_UPLOAD_BYTES} bytes)'
    if size <= 0:
        return 'file is empty'
    return None


def _save_upload(file_storage):
    """Save an uploaded FileStorage to uploads/. UUID-prefixed to avoid collision.
    Returns (stored_name, public_url, absolute_local_path).
    """
    base_url = (os.environ.get('PUBLIC_BASE_URL') or os.environ.get('APPLICATION_BASE_URL') or '').rstrip('/')
    safe_name = secure_filename(file_storage.filename) or 'upload.bin'
    unique_name = f"{uuid.uuid4().hex[:12]}_{safe_name}"
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    target_path = os.path.join(UPLOAD_DIR, unique_name)
    file_storage.save(target_path)
    public_url = f"{base_url}/{UPLOAD_DIR}/{url_quote(unique_name)}"
    return unique_name, public_url, os.path.abspath(target_path)


def _delete_local_file(file_url):
    """Best-effort removal of a locally-stored upload. Silently ignores paths outside uploads/."""
    if not file_url:
        return
    try:
        parsed = urlparse(file_url)
        url_path = parsed.path or file_url
        if '/uploads/' not in url_path:
            return
        relative = url_path.split('/uploads/', 1)[1]
        # guard against path traversal: reject anything with '..' segment
        if '..' in relative.split('/'):
            return
        abs_upload_dir = os.path.abspath(UPLOAD_DIR)
        candidate = os.path.abspath(os.path.join(UPLOAD_DIR, relative))
        if not candidate.startswith(abs_upload_dir + os.sep):
            return
        if os.path.isfile(candidate):
            os.remove(candidate)
            logger.info(f"Deleted local upload: {candidate}")
    except Exception as e:
        logger.warning(f"Failed to delete local file for url={file_url}: {e}")


# ---------- CREATORS ----------

@edit_bp.route('/<int:publication_id>/creators', methods=['POST'])
@jwt_required()
def add_creator(publication_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    family_name = (data.get('family_name') or '').strip()
    if not family_name:
        return jsonify({'error': 'family_name is required'}), 400

    role_id = data.get('role_id')
    if not role_id:
        author_role = CreatorsRoles.query.filter_by(role_name='Author').first()
        if not author_role:
            return jsonify({'error': 'role_id is required; default Author role not configured'}), 400
        role_id = author_role.role_id

    identifier_value = (data.get('identifier') or '')[:500]
    identifier_type_value = (data.get('identifier_type') or '')[:50]

    # Mirror the create flow: keep the NationalIdResearcher registry in sync
    # when a national-ID creator is attached. `country` is a registry column
    # (not a creator column), so it only arrives in this payload — and the
    # registry key is (national_id_number, country), so country is required.
    if identifier_type_value == 'national_id':
        # Trim + cap to the registry column length (100) so the creator row
        # and the registry can't diverge on whitespace or overflow.
        identifier_value = identifier_value.strip()[:100]
        registry_country = (data.get('country') or '').strip()
        if not identifier_value:
            return jsonify({'error': 'identifier (national ID number) is required for national_id creators'}), 400
        if not registry_country:
            return jsonify({'error': 'country is required for national_id creators'}), 400
        existing_researcher = NationalIdResearcher.query.filter_by(
            national_id_number=identifier_value,
            country=registry_country,
        ).first()
        if not existing_researcher:
            db.session.add(NationalIdResearcher(
                name=family_name,
                national_id_number=identifier_value,
                country=registry_country,
            ))
        elif existing_researcher.name != family_name:
            existing_researcher.name = family_name

    creator = PublicationCreators(
        publication_id=publication_id,
        family_name=family_name[:255],
        given_name=(data.get('given_name') or '')[:255],
        identifier=identifier_value,
        identifier_type=identifier_type_value,
        role_id=role_id,
        affiliation=(data.get('affiliation') or None),
    )
    db.session.add(creator)
    db.session.flush()
    _audit(publication_id, user_id, 'CREATE_CREATOR',
           field_name='publication_creators',
           new_value=f"{creator.given_name} {creator.family_name}")
    db.session.commit()
    return jsonify({'message': 'Creator added', 'id': creator.id}), 201


@edit_bp.route('/<int:publication_id>/creators/<int:creator_id>', methods=['PUT'])
@jwt_required()
def update_creator(publication_id, creator_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    creator = PublicationCreators.query.filter_by(id=creator_id, publication_id=publication_id).first()
    if not creator:
        return jsonify({'error': 'Creator not found for this publication'}), 404

    data = request.get_json(silent=True) or {}
    changes = {}
    for field in ('family_name', 'given_name', 'identifier', 'identifier_type', 'affiliation', 'role_id'):
        if field in data:
            old = getattr(creator, field)
            new = data[field]
            if old != new:
                setattr(creator, field, new)
                changes[field] = (old, new)

    if changes:
        for field, (old, new) in changes.items():
            _audit(publication_id, user_id, 'UPDATE_CREATOR',
                   field_name=f'creator.{field}', old_value=old, new_value=new)
        db.session.commit()
    return jsonify({'message': 'Creator updated', 'id': creator.id, 'changes': list(changes.keys())}), 200


@edit_bp.route('/<int:publication_id>/creators/<int:creator_id>', methods=['DELETE'])
@jwt_required()
def delete_creator(publication_id, creator_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    creator = PublicationCreators.query.filter_by(id=creator_id, publication_id=publication_id).first()
    if not creator:
        return jsonify({'error': 'Creator not found'}), 404

    label = f"{creator.given_name} {creator.family_name}"
    db.session.delete(creator)
    _audit(publication_id, user_id, 'DELETE_CREATOR',
           field_name='publication_creators', old_value=label)
    db.session.commit()
    return jsonify({'message': 'Creator deleted'}), 200


# ---------- ORGANIZATIONS ----------

def _extract_isni_digits(identifier_value):
    """Strip URL/separator formatting from an ISNI, keeping the 16-char body.

    The last character of an ISNI is a MOD 11-2 check digit that can be 'X',
    so a digits-only filter would corrupt those identifiers.
    """
    body = ''.join(ch for ch in identifier_value.upper() if ch.isdigit() or ch == 'X')
    return body[-16:] or None

@edit_bp.route('/<int:publication_id>/organizations', methods=['POST'])
@jwt_required()
def add_organization(publication_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    org_type = (data.get('type') or '').strip()
    if not name or not org_type:
        return jsonify({'error': 'name and type are required'}), 400

    identifier_type = (data.get('identifier_type') or None)
    identifier_value = (data.get('identifier') or None)
    isni_value = (data.get('isni') or None)
    ringgold_id_value = (data.get('ringgold_id') or None)
    # Mirror the create-flow backfill (publications.py) so the dedicated
    # cross-ref columns stay lossless regardless of which client sent the row.
    if not isni_value and identifier_type == 'isni' and identifier_value:
        isni_value = _extract_isni_digits(identifier_value)
    if not ringgold_id_value and identifier_type == 'ringgold' and identifier_value:
        ringgold_id_value = identifier_value

    org = PublicationOrganization(
        publication_id=publication_id,
        name=name[:255],
        type=org_type[:255],
        other_name=(data.get('other_name') or None),
        country=(data.get('country') or None),
        identifier_type=identifier_type,
        identifier=identifier_value,
        isni=isni_value,
        ringgold_id=ringgold_id_value,
        rrid=(data.get('rrid') or None),
    )
    db.session.add(org)
    db.session.flush()
    _audit(publication_id, user_id, 'CREATE_ORGANIZATION',
           field_name='publication_organizations', new_value=org.name)
    db.session.commit()
    return jsonify({'message': 'Organization added', 'id': org.id}), 201


@edit_bp.route('/<int:publication_id>/organizations/<int:org_id>', methods=['PUT'])
@jwt_required()
def update_organization(publication_id, org_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    org = PublicationOrganization.query.filter_by(id=org_id, publication_id=publication_id).first()
    if not org:
        return jsonify({'error': 'Organization not found'}), 404

    data = request.get_json(silent=True) or {}
    changes = {}
    for field in ('name', 'type', 'other_name', 'country', 'identifier_type', 'identifier', 'isni', 'ringgold_id', 'rrid'):
        if field in data:
            old = getattr(org, field)
            new = data[field]
            if old != new:
                setattr(org, field, new)
                changes[field] = (old, new)

    # Same backfill as add_organization: if the update left an ISNI/Ringgold
    # row without its dedicated cross-ref column, derive it from the primary
    # identifier so the columns can't drift apart. When the field was already
    # changed this request, keep its true pre-request value in the audit entry.
    if org.identifier_type == 'isni' and org.identifier and not org.isni:
        derived_isni = _extract_isni_digits(org.identifier)
        if derived_isni:
            previous_isni = changes['isni'][0] if 'isni' in changes else org.isni
            org.isni = derived_isni
            changes['isni'] = (previous_isni, derived_isni)
    if org.identifier_type == 'ringgold' and org.identifier and not org.ringgold_id:
        previous_ringgold_id = changes['ringgold_id'][0] if 'ringgold_id' in changes else org.ringgold_id
        org.ringgold_id = org.identifier
        changes['ringgold_id'] = (previous_ringgold_id, org.identifier)

    if changes:
        for field, (old, new) in changes.items():
            _audit(publication_id, user_id, 'UPDATE_ORGANIZATION',
                   field_name=f'organization.{field}', old_value=old, new_value=new)
        db.session.commit()
    return jsonify({'message': 'Organization updated', 'id': org.id, 'changes': list(changes.keys())}), 200


@edit_bp.route('/<int:publication_id>/organizations/<int:org_id>', methods=['DELETE'])
@jwt_required()
def delete_organization(publication_id, org_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    org = PublicationOrganization.query.filter_by(id=org_id, publication_id=publication_id).first()
    if not org:
        return jsonify({'error': 'Organization not found'}), 404

    label = org.name
    db.session.delete(org)
    _audit(publication_id, user_id, 'DELETE_ORGANIZATION',
           field_name='publication_organizations', old_value=label)
    db.session.commit()
    return jsonify({'message': 'Organization deleted'}), 200


# ---------- FUNDERS ----------

@edit_bp.route('/<int:publication_id>/funders', methods=['POST'])
@jwt_required()
def add_funder(publication_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    funder_type = (data.get('type') or '').strip()
    if not name or not funder_type:
        return jsonify({'error': 'name and type are required'}), 400

    funder_type_id = data.get('funder_type_id')
    try:
        funder_type_id = int(funder_type_id) if funder_type_id is not None else 1
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid funder_type_id'}), 400
    if not FunderTypes.query.filter_by(id=funder_type_id).first():
        return jsonify({'error': f'Unknown funder_type_id {funder_type_id}'}), 400

    funder = PublicationFunders(
        publication_id=publication_id,
        name=name[:255],
        type=funder_type[:255],
        funder_type_id=funder_type_id,
        other_name=(data.get('other_name') or None),
        country=(data.get('country') or None),
        identifier_type=(data.get('identifier_type') or None),
        identifier=(data.get('identifier') or None),
    )
    db.session.add(funder)
    db.session.flush()
    _audit(publication_id, user_id, 'CREATE_FUNDER',
           field_name='publication_funders', new_value=funder.name)
    db.session.commit()
    return jsonify({'message': 'Funder added', 'id': funder.id}), 201


@edit_bp.route('/<int:publication_id>/funders/<int:funder_id>', methods=['PUT'])
@jwt_required()
def update_funder(publication_id, funder_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    funder = PublicationFunders.query.filter_by(id=funder_id, publication_id=publication_id).first()
    if not funder:
        return jsonify({'error': 'Funder not found'}), 404

    data = request.get_json(silent=True) or {}
    # Validate funder_type_id if provided
    if 'funder_type_id' in data:
        try:
            new_ft = int(data['funder_type_id'])
        except (ValueError, TypeError):
            return jsonify({'error': 'Invalid funder_type_id'}), 400
        if not FunderTypes.query.filter_by(id=new_ft).first():
            return jsonify({'error': f'Unknown funder_type_id {new_ft}'}), 400
        data['funder_type_id'] = new_ft

    changes = {}
    for field in ('name', 'type', 'funder_type_id', 'other_name', 'country', 'identifier_type', 'identifier'):
        if field in data:
            old = getattr(funder, field)
            new = data[field]
            if old != new:
                setattr(funder, field, new)
                changes[field] = (old, new)

    if changes:
        for field, (old, new) in changes.items():
            _audit(publication_id, user_id, 'UPDATE_FUNDER',
                   field_name=f'funder.{field}', old_value=old, new_value=new)
        db.session.commit()
    return jsonify({'message': 'Funder updated', 'id': funder.id, 'changes': list(changes.keys())}), 200


@edit_bp.route('/<int:publication_id>/funders/<int:funder_id>', methods=['DELETE'])
@jwt_required()
def delete_funder(publication_id, funder_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    funder = PublicationFunders.query.filter_by(id=funder_id, publication_id=publication_id).first()
    if not funder:
        return jsonify({'error': 'Funder not found'}), 404

    label = funder.name
    db.session.delete(funder)
    _audit(publication_id, user_id, 'DELETE_FUNDER',
           field_name='publication_funders', old_value=label)
    db.session.commit()
    return jsonify({'message': 'Funder deleted'}), 200


# ---------- PROJECTS ----------

def _project_identifier_fields(data):
    """
    raid_id / identifier / identifier_type for a project payload. With a RAiD,
    the stored identifier is always the resolvable link (as on create), not
    the bare ID the edit form sends. Without one, the payload is kept as sent.
    """
    raid_id = (data.get('raid_id') or '').strip()
    if raid_id:
        return {'raid_id': raid_id, 'identifier': build_raid_link(raid_id), 'identifier_type': 'raid'}
    return {
        'raid_id': None,
        'identifier': data.get('identifier') or None,
        'identifier_type': data.get('identifier_type') or None,
    }


@edit_bp.route('/<int:publication_id>/projects', methods=['POST'])
@jwt_required()
def add_project(publication_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if not title:
        return jsonify({'error': 'title is required'}), 400

    project = PublicationProjects(
        publication_id=publication_id,
        title=title[:255],
        description=(data.get('description') or ''),
        **_project_identifier_fields(data),
    )
    db.session.add(project)
    db.session.flush()
    _audit(publication_id, user_id, 'CREATE_PROJECT',
           field_name='publication_projects', new_value=project.title)
    db.session.commit()
    return jsonify({'message': 'Project added', 'id': project.id}), 201


@edit_bp.route('/<int:publication_id>/projects/<int:project_id>', methods=['PUT'])
@jwt_required()
def update_project(publication_id, project_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    project = PublicationProjects.query.filter_by(id=project_id, publication_id=publication_id).first()
    if not project:
        return jsonify({'error': 'Project not found'}), 404

    data = request.get_json(silent=True) or {}
    if 'raid_id' in data:
        data = {**data, **_project_identifier_fields(data)}
    changes = {}
    for field in ('title', 'description', 'raid_id', 'identifier', 'identifier_type'):
        if field in data:
            old = getattr(project, field)
            new = data[field]
            if old != new:
                setattr(project, field, new)
                changes[field] = (old, new)

    if changes:
        for field, (old, new) in changes.items():
            _audit(publication_id, user_id, 'UPDATE_PROJECT',
                   field_name=f'project.{field}', old_value=old, new_value=new)
        db.session.commit()
    return jsonify({'message': 'Project updated', 'id': project.id, 'changes': list(changes.keys())}), 200


@edit_bp.route('/<int:publication_id>/projects/<int:project_id>', methods=['DELETE'])
@jwt_required()
def delete_project(publication_id, project_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    project = PublicationProjects.query.filter_by(id=project_id, publication_id=publication_id).first()
    if not project:
        return jsonify({'error': 'Project not found'}), 404

    label = project.title
    db.session.delete(project)
    _audit(publication_id, user_id, 'DELETE_PROJECT',
           field_name='publication_projects', old_value=label)
    db.session.commit()
    return jsonify({'message': 'Project deleted'}), 200


# ---------- FILES (publications_files) ----------

# publications_files.identifier holds the identifier-TYPE id the public page
# labels the file with (1 = APA Handle iD, 3 = CrossRef) and
# generated_identifier holds the identifier it shows. A Crossref file uses the
# same shape as the create flow: type 3, the DOI as generated_identifier, and
# the minted Cordra handle kept separately in handle_identifier. Before this,
# edit mode always wrote type 1 + the handle, so a file saved with a DOI showed
# up publicly as "APA Handle iD" with no DOI anywhere.
APA_HANDLE_TYPE_ID = '1'
CROSSREF_TYPE_ID = '3'


def _identifier_columns(doi, handle):
    if doi:
        return {'identifier': CROSSREF_TYPE_ID, 'generated_identifier': doi[:100]}
    return {'identifier': APA_HANDLE_TYPE_ID, 'generated_identifier': (handle or '')[:100]}


# ---------- publication date and licence on publication files ----------

def _new_file_rights():
    """
    The publication date and licence of a publication file being added, from the
    form. Both are optional; when a licence is given, "rights_declaration" must
    be "true". Validated before any handle is minted.
    Returns ({column: value}, licence_or_None, None) or (None, None, error_response).
    """
    try:
        date_value, precision = parse_publication_date_input(request.form.get('publication_date'))
        licence = resolve_license_input(request.form.get('license_id'))
    except ValueError as e:
        return None, None, (jsonify({'error': str(e)}), 400)
    if licence is not None and not is_rights_declared(request.form.get('rights_declaration')):
        return None, None, (jsonify({'error': RIGHTS_DECLARATION_REQUIRED_MESSAGE}), 400)
    columns = {
        'publication_date': date_value,
        'publication_date_precision': precision,
        'license_id': licence.id if licence else None,
    }
    return columns, licence, None


def _file_rights_updates(pub_file, data):
    """
    Validate a PUT body's publication_date and license_id for a publication file.

    Same three states as the other fields, for both: an omitted field (or
    "undefined") keeps the value, "" or null clears it, a value sets it. Setting
    or changing the licence needs "rights_declaration": true; clearing doesn't.
    Returns ({column: new_value}, new_licence_or_None, None) or (None, None, error_response).
    """
    updates = {}
    if 'publication_date' in data and str(data['publication_date']).strip() != 'undefined':
        raw_date = data['publication_date']
        try:
            date_value, precision = parse_publication_date_input('' if raw_date is None else str(raw_date))
        except ValueError as e:
            return None, None, (jsonify({'error': str(e)}), 400)
        updates['publication_date'] = date_value
        updates['publication_date_precision'] = precision
    new_licence = None
    if 'license_id' in data and str(data['license_id']).strip() != 'undefined':
        raw_licence = data['license_id']
        if is_blank_input(raw_licence):
            if pub_file.license_id is not None:
                updates['license_id'] = None
        else:
            try:
                new_licence = resolve_license_input(raw_licence)
            except ValueError as e:
                return None, None, (jsonify({'error': str(e)}), 400)
            if new_licence.id == pub_file.license_id:
                new_licence = None
            elif not is_rights_declared(data.get('rights_declaration')):
                return None, None, (jsonify({'error': RIGHTS_DECLARATION_REQUIRED_MESSAGE}), 400)
            else:
                updates['license_id'] = new_licence.id
    return updates, new_licence, None


def _apply_file_rights_updates(pub_file, updates, new_licence, changes):
    """Apply _file_rights_updates' result, recording readable before/after values in changes."""
    old_date = publication_date_of(pub_file)
    old_licence = pub_file.license
    for field, value in updates.items():
        setattr(pub_file, field, value)
    if 'license_id' in updates:
        pub_file.license = new_licence  # None when cleared
        changes['license'] = (old_licence.code if old_licence else None,
                              new_licence.code if new_licence else None)
    new_date = publication_date_of(pub_file)
    if 'publication_date' in updates and new_date != old_date:
        changes['publication_date'] = (old_date, new_date)


def _file_rights_response(pub_file):
    """The date and licence returned after adding or updating a publication file."""
    return {
        'publication_date': publication_date_of(pub_file),
        'license': license_summary(pub_file.license),
    }


@edit_bp.route('/<int:publication_id>/files', methods=['POST'])
@jwt_required()
def add_file(publication_id):
    """Upload a new file OR add external video URL + mint Cordra child handle."""
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err

    title = (request.form.get('title') or '').strip()
    description = (request.form.get('description') or '').strip()
    publication_type_id_raw = request.form.get('publication_type_id', '1')
    video_url_raw = (request.form.get('video_url') or '').strip()
    uploaded = request.files.get('file')

    # Optional external identifier (e.g. an existing CrossRef DOI the
    # researcher wants to record against this file). Stored as 'DOI' to match
    # the assign-docid flow — the UI labels the dropdown option "CrossRef".
    ext_id_type_raw = (request.form.get('external_identifier_type') or '').strip()
    ext_id_value_raw = (request.form.get('external_identifier_value') or '').strip()
    ext_identifier = None
    ext_identifier_type = None
    if ext_id_type_raw or ext_id_value_raw:
        if not ext_id_type_raw:
            return jsonify({
                'error': "external_identifier_type is required when "
                         "external_identifier_value is supplied."
            }), 400
        if ext_id_type_raw != 'DOI':
            return jsonify({
                'error': "external_identifier_type must be 'DOI' (the only external "
                         "identifier supported here today)."
            }), 400
        if not ext_id_value_raw:
            return jsonify({
                'error': "external_identifier_value is required when "
                         "external_identifier_type='DOI' is supplied."
            }), 400
        coerced = _coerce_real_doi(ext_id_value_raw)
        if coerced is None:
            return jsonify({
                'error': "Invalid DOI: must look like 10.xxxx/..."
            }), 400
        if len(coerced) > 100:
            return jsonify({
                'error': "DOI too long (max 100 characters after URL-prefix stripping)."
            }), 400
        ext_identifier = coerced
        ext_identifier_type = 'DOI'

    if not title:
        return jsonify({'error': 'title is required'}), 400

    try:
        publication_type_id = int(publication_type_id_raw)
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid publication_type_id'}), 400

    # Optional publication_date and license_id; rights_declaration when licensed.
    rights_columns, licence, rights_error = _new_file_rights()
    if rights_error:
        return rights_error

    # Branch: external video URL (no upload), OR file upload
    if video_url_raw:
        if not video_url_raw.startswith(('http://', 'https://')):
            video_url_raw = 'https://' + video_url_raw
        minted = IdentifierService.generate_handle()
        if not minted:
            return jsonify({'error': 'Cordra handle mint failed'}), 502

        pub_file = PublicationFiles(
            publication_id=publication_id,
            title=title[:255],
            description=description,
            publication_type_id=publication_type_id,
            file_name='',
            file_type='video/external',
            file_url=video_url_raw[:255],
            **_identifier_columns(ext_identifier, minted),
            handle_identifier=minted[:100],
            external_identifier=ext_identifier,
            external_identifier_type=ext_identifier_type,
            **rights_columns,
            **external_checksum_fields()
        )
        db.session.add(pub_file)
        db.session.flush()
        audit_label = f"{title} (video) ({minted})"
        if ext_identifier:
            audit_label += f" doi={ext_identifier}"
        _audit(publication_id, user_id, 'CREATE_FILE',
               field_name='publications_files', new_value=audit_label)
        if licence is not None:
            _audit(publication_id, user_id, 'RIGHTS_DECLARED', field_name='license',
                   new_value=rights_declaration_record({pub_file.id: licence}))
        db.session.commit()
        return jsonify({
            'message': 'Video link added',
            'id': pub_file.id,
            'handle': minted,
            'file_url': video_url_raw,
            **_file_rights_response(pub_file),
        }), 201

    # File upload branch
    validation_error = _validate_upload(uploaded)
    if validation_error:
        return jsonify({'error': validation_error}), 400

    # Mint FIRST — if Cordra is down, don't waste disk.
    minted = IdentifierService.generate_handle()
    if not minted:
        return jsonify({'error': 'Cordra handle mint failed'}), 502

    file_name, file_url, _abs_path = _save_upload(uploaded)

    pub_file = PublicationFiles(
        publication_id=publication_id,
        title=title[:255],
        description=description,
        publication_type_id=publication_type_id,
        file_name=file_name[:255],
        file_type=(uploaded.mimetype or 'application/octet-stream')[:100],
        file_url=file_url[:255],
        **_identifier_columns(ext_identifier, minted),
        handle_identifier=minted[:100],
        external_identifier=ext_identifier,
        external_identifier_type=ext_identifier_type,
        **rights_columns,
        **checksum_fields_for_upload(_abs_path, file_url)
    )
    db.session.add(pub_file)
    db.session.flush()
    audit_label = f"{title} ({minted})"
    if ext_identifier:
        audit_label += f" doi={ext_identifier}"
    _audit(publication_id, user_id, 'CREATE_FILE',
           field_name='publications_files', new_value=audit_label)
    if licence is not None:
        _audit(publication_id, user_id, 'RIGHTS_DECLARED', field_name='license',
               new_value=rights_declaration_record({pub_file.id: licence}))
    db.session.commit()
    return jsonify({
        'message': 'File added',
        'id': pub_file.id,
        'handle': minted,
        'file_url': file_url,
        **_file_rights_response(pub_file),
    }), 201


@edit_bp.route('/<int:publication_id>/files/<int:file_id>', methods=['PUT'])
@jwt_required()
def update_file(publication_id, file_id):
    """Update metadata on an existing file row.

    Mutable: title, description, publication_type_id, publication_date,
    license_id ("" clears it; setting one needs "rights_declaration": true), plus the external
    identifier pair (external_identifier_type + external_identifier_value).
    file_url, file_name and file_type are immutable — attempts to change them
    are silently ignored to keep Cordra + disk state in sync. The external
    identifier pair has three-state semantics:
    omitted fields = no change · empty string = clear · non-empty = set.
    Setting or clearing it also moves identifier/generated_identifier between
    CrossRef (3 + the DOI) and APA Handle iD (1 + the handle); clearing it on a
    row that has no handle yet mints one.
    """
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    pub_file = PublicationFiles.query.filter_by(id=file_id, publication_id=publication_id).first()
    if not pub_file:
        return jsonify({'error': 'File not found'}), 404

    data = request.get_json(silent=True) or {}
    rights_updates, new_licence, rights_error = _file_rights_updates(pub_file, data)
    if rights_error:
        return rights_error
    changes = {}
    _apply_file_rights_updates(pub_file, rights_updates, new_licence, changes)
    for field in ('title', 'description', 'publication_type_id'):
        if field not in data:
            continue
        new_value = data[field]
        # Same rule as add_file. The edit form used to blank a file's title
        # when its identifier type was switched, and this route saved it.
        if field == 'title' and not str(new_value or '').strip():
            return jsonify({'error': 'title is required'}), 400
        if field == 'publication_type_id':
            try:
                new_value = int(new_value)
            except (ValueError, TypeError):
                return jsonify({'error': 'Invalid publication_type_id'}), 400
        elif isinstance(new_value, str):
            new_value = new_value[:255] if field == 'title' else new_value
        old_value = getattr(pub_file, field)
        if old_value != new_value:
            setattr(pub_file, field, new_value)
            changes[field] = (old_value, new_value)

    # External identifier (Crossref DOI tagging). Three-state semantics:
    #   - field omitted entirely from body  -> no change (leave column alone)
    #   - field present and empty string    -> clear (set NULL)
    #   - field present and non-empty       -> validate via _coerce_real_doi and write
    # Type and value travel together — sending only one is a 400 to catch UI bugs.
    has_ext_type = 'external_identifier_type' in data
    has_ext_value = 'external_identifier_value' in data
    if has_ext_type or has_ext_value:
        if has_ext_type != has_ext_value:
            return jsonify({
                'error': "external_identifier_type and external_identifier_value must "
                         "be sent together (or both omitted)."
            }), 400
        raw_type = data.get('external_identifier_type')
        raw_value = data.get('external_identifier_value')
        ext_type_str = (raw_type or '').strip() if isinstance(raw_type, str) else ''
        ext_value_str = (raw_value or '').strip() if isinstance(raw_value, str) else ''
        # Both empty -> clear the existing identifier.
        if not ext_type_str and not ext_value_str:
            new_ext_id = None
            new_ext_type = None
        else:
            if ext_type_str != 'DOI':
                return jsonify({
                    'error': "external_identifier_type must be 'DOI' (the only external "
                             "identifier supported here today)."
                }), 400
            if not ext_value_str:
                return jsonify({
                    'error': "external_identifier_value is required when "
                             "external_identifier_type='DOI' is supplied."
                }), 400
            coerced = _coerce_real_doi(ext_value_str)
            if coerced is None:
                return jsonify({'error': 'Invalid DOI: must look like 10.xxxx/...'}), 400
            if len(coerced) > 100:
                return jsonify({
                    'error': 'DOI too long (max 100 characters after URL-prefix stripping).'
                }), 400
            new_ext_id = coerced
            new_ext_type = 'DOI'

        # Switching back to APA Handle iD shows the row's own handle. Some
        # older rows keep it only in generated_identifier; reuse that. Older
        # Crossref rows have none at all, so mint one (before any column
        # changes, so a Cordra failure leaves the row as it was).
        handle = pub_file.handle_identifier
        existing = pub_file.generated_identifier
        if not new_ext_id and not handle and IdentifierService.is_handle(existing) \
                and not _coerce_real_doi(existing):
            handle = existing
        if not new_ext_id and not handle:
            handle = IdentifierService.generate_handle()
            if not handle:
                db.session.rollback()
                return jsonify({'error': 'Cordra handle mint failed'}), 502

        new_values = {
            'external_identifier': new_ext_id,
            'external_identifier_type': new_ext_type,
            'handle_identifier': handle[:100] if handle else handle,
            **_identifier_columns(new_ext_id, handle),
        }
        for field, new_value in new_values.items():
            old_value = getattr(pub_file, field)
            if old_value != new_value:
                setattr(pub_file, field, new_value)
                changes[field] = (old_value, new_value)

    if changes:
        for field, (old, new) in changes.items():
            _audit(publication_id, user_id, 'UPDATE_FILE',
                   field_name=f'file.{field}', old_value=old, new_value=new)
        if new_licence is not None:
            _audit(publication_id, user_id, 'RIGHTS_DECLARED', field_name='license',
                   new_value=rights_declaration_record({pub_file.id: new_licence}))
        db.session.commit()
    return jsonify({
        'message': 'File updated',
        'id': pub_file.id,
        'changes': list(changes.keys()),
        **_file_rights_response(pub_file),
    }), 200


@edit_bp.route('/<int:publication_id>/files/<int:file_id>/replace', methods=['POST'])
@jwt_required()
def replace_file(publication_id, file_id):
    """Swap the stored file on an existing row, keeping everything else.

    Title, description, publication type, the Cordra handle and any Crossref
    DOI all stay as they are; only the file itself (name, type, URL,
    checksum) changes. Without this, replacing a file meant remove + attach,
    which lost the row's title and identifiers. No new handle is minted:
    push_to_cordra.py rewrites the handle record's fileUrl from the row, so
    the publication's updated_at is bumped to bring it into the next sync.
    """
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    pub_file = PublicationFiles.query.filter_by(id=file_id, publication_id=publication_id).first()
    if not pub_file:
        return jsonify({'error': 'File not found'}), 404

    uploaded = request.files.get('file')
    validation_error = _validate_upload(uploaded)
    if validation_error:
        return jsonify({'error': validation_error}), 400

    old_file_name = pub_file.file_name
    old_file_url = pub_file.file_url
    file_name, file_url, abs_path = _save_upload(uploaded)
    try:
        pub_file.file_name = file_name[:255]
        pub_file.file_type = (uploaded.mimetype or 'application/octet-stream')[:100]
        pub_file.file_url = file_url[:255]
        for field, value in checksum_fields_for_upload(abs_path, file_url).items():
            setattr(pub_file, field, value)
        publication.updated_at = datetime.utcnow()
        _audit(publication_id, user_id, 'REPLACE_FILE',
               field_name='file.file_name', old_value=old_file_name, new_value=file_name)
        db.session.commit()
    except Exception:
        db.session.rollback()
        _delete_local_file(file_url)
        logger.exception(f"Replacing file {file_id} on publication {publication_id} failed")
        return jsonify({'error': 'Could not replace the file'}), 500

    _delete_local_file(old_file_url)
    return jsonify({
        'message': 'File replaced',
        'id': pub_file.id,
        'file_name': file_name,
        'file_url': file_url,
    }), 200


@edit_bp.route('/<int:publication_id>/files/<int:file_id>', methods=['DELETE'])
@jwt_required()
def delete_file(publication_id, file_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    pub_file = PublicationFiles.query.filter_by(id=file_id, publication_id=publication_id).first()
    if not pub_file:
        return jsonify({'error': 'File not found'}), 404

    label = pub_file.title
    saved_url = pub_file.file_url
    db.session.delete(pub_file)
    _audit(publication_id, user_id, 'DELETE_FILE',
           field_name='publications_files', old_value=label)
    db.session.commit()
    _delete_local_file(saved_url)
    return jsonify({'message': 'File deleted'}), 200


# ---------- DOCUMENTS (publication_documents) ----------

@edit_bp.route('/<int:publication_id>/documents', methods=['POST'])
@jwt_required()
def add_document(publication_id):
    """Upload a new document OR add external video URL + mint Cordra child handle."""
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err

    title = (request.form.get('title') or '').strip()
    description = (request.form.get('description') or '').strip()
    publication_type_id_raw = request.form.get('publication_type_id', '1')
    identifier_type_id_raw = request.form.get('identifier_type_id', '1')
    video_url_raw = (request.form.get('video_url') or '').strip()
    uploaded = request.files.get('file')

    if not title:
        return jsonify({'error': 'title is required'}), 400

    try:
        publication_type_id = int(publication_type_id_raw)
        identifier_type_id = int(identifier_type_id_raw)
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid publication_type_id or identifier_type_id'}), 400

    # Branch: external video URL (no upload), OR file upload
    if video_url_raw:
        if not video_url_raw.startswith(('http://', 'https://')):
            video_url_raw = 'https://' + video_url_raw
        minted = IdentifierService.generate_handle()
        if not minted:
            return jsonify({'error': 'Cordra handle mint failed'}), 502

        pub_doc = PublicationDocuments(
            publication_id=publication_id,
            title=title[:255],
            description=description,
            publication_type_id=publication_type_id,
            file_url=video_url_raw[:255],
            identifier_type_id=identifier_type_id,
            generated_identifier=minted[:255],
            handle_identifier=minted[:100],
            **external_checksum_fields()
        )
        db.session.add(pub_doc)
        db.session.flush()
        _audit(publication_id, user_id, 'CREATE_DOCUMENT',
               field_name='publication_documents', new_value=f"{title} (video) ({minted})")
        db.session.commit()
        return jsonify({
            'message': 'Video link added as document',
            'id': pub_doc.id,
            'handle': minted,
            'file_url': video_url_raw,
        }), 201

    # File upload branch
    validation_error = _validate_upload(uploaded)
    if validation_error:
        return jsonify({'error': validation_error}), 400

    minted = IdentifierService.generate_handle()
    if not minted:
        return jsonify({'error': 'Cordra handle mint failed'}), 502

    _file_name, file_url, _abs_path = _save_upload(uploaded)

    pub_doc = PublicationDocuments(
        publication_id=publication_id,
        title=title[:255],
        description=description,
        publication_type_id=publication_type_id,
        file_url=file_url[:255],
        identifier_type_id=identifier_type_id,
        generated_identifier=minted[:255],
        handle_identifier=minted[:100],
        **checksum_fields_for_upload(_abs_path, file_url)
    )
    db.session.add(pub_doc)
    db.session.flush()
    _audit(publication_id, user_id, 'CREATE_DOCUMENT',
           field_name='publication_documents', new_value=f"{title} ({minted})")
    db.session.commit()
    return jsonify({
        'message': 'Document added',
        'id': pub_doc.id,
        'handle': minted,
        'file_url': file_url,
    }), 201


@edit_bp.route('/<int:publication_id>/documents/<int:document_id>', methods=['PUT'])
@jwt_required()
def update_document(publication_id, document_id):
    """Update metadata on an existing document row.

    Only title, description, publication_type_id, and identifier_type_id are
    mutable. file_url, generated_identifier, handle_identifier are immutable.
    """
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    pub_doc = PublicationDocuments.query.filter_by(id=document_id, publication_id=publication_id).first()
    if not pub_doc:
        return jsonify({'error': 'Document not found'}), 404

    data = request.get_json(silent=True) or {}
    changes = {}
    for field in ('title', 'description', 'publication_type_id', 'identifier_type_id'):
        if field not in data:
            continue
        new_value = data[field]
        if field in ('publication_type_id', 'identifier_type_id'):
            try:
                new_value = int(new_value)
            except (ValueError, TypeError):
                return jsonify({'error': f'Invalid {field}'}), 400
        elif field == 'title' and isinstance(new_value, str):
            new_value = new_value[:255]
        old_value = getattr(pub_doc, field)
        if old_value != new_value:
            setattr(pub_doc, field, new_value)
            changes[field] = (old_value, new_value)

    if changes:
        for field, (old, new) in changes.items():
            _audit(publication_id, user_id, 'UPDATE_DOCUMENT',
                   field_name=f'document.{field}', old_value=old, new_value=new)
        db.session.commit()
    return jsonify({'message': 'Document updated', 'id': pub_doc.id, 'changes': list(changes.keys())}), 200


@edit_bp.route('/<int:publication_id>/documents/<int:document_id>', methods=['DELETE'])
@jwt_required()
def delete_document(publication_id, document_id):
    publication, user_id, err = _authorize(publication_id)
    if err:
        return err
    pub_doc = PublicationDocuments.query.filter_by(id=document_id, publication_id=publication_id).first()
    if not pub_doc:
        return jsonify({'error': 'Document not found'}), 404

    label = pub_doc.title
    saved_url = pub_doc.file_url
    db.session.delete(pub_doc)
    _audit(publication_id, user_id, 'DELETE_DOCUMENT',
           field_name='publication_documents', old_value=label)
    db.session.commit()
    _delete_local_file(saved_url)
    return jsonify({'message': 'Document deleted'}), 200

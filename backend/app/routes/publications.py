# app/routes/publications.py
import logging
from logging.handlers import RotatingFileHandler
import os
import uuid
from werkzeug.utils import secure_filename
from flask import Blueprint, jsonify, request, Response, abort, g
from flask_jwt_extended import JWTManager, create_access_token, jwt_required, get_jwt_identity, verify_jwt_in_request
from app.utils.sanitize_html import sanitize_rich_text
from app.utils.raid_links import build_raid_link
from app.utils.publication_dates import (
    created_at_of, parse_publication_date_input, publication_date_of,
)
from app.utils.licenses import (
    RIGHTS_DECLARATION_REQUIRED_MESSAGE, RIGHTS_DECLARATION_TEXT,
    RIGHTS_DECLARATION_VERSION, is_rights_declared, license_details, license_summary,
    resolve_license_input, rights_declaration_record,
)
from app.utils.locations import (
    FACILITY_TYPES, LOCATION_REQUIRED_MESSAGE, location_to_dict, read_location_form,
    requires_location,
)
from app import db
from app.models import Publications,PublicationFiles,PublicationDocuments,PublicationCreators,PublicationOrganization,PublicationFunders,PublicationProjects,DocidRrid,NationalIdResearcher,Licenses,PublicationLocation
from app.models import ResourceTypes,FunderTypes,CreatorsRoles,creatorsIdentifiers,PublicationIdentifierTypes,PublicationTypes,UserAccount,PublicationDrafts,PublicationAuditTrail,AccountTypes
from app.models import DSPACE_WITHHELD_STATUSES
# from app.service_codra import push_apa_metadata
# CORDRA imports removed - functionality moved to push_to_cordra.py script
# from app.service_codra import update_object
from app.service_identifiers import IdentifierService
from app.utils_checksum import checksum_fields_for_upload, external_checksum_fields
from sqlalchemy import and_, desc, func, or_
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlsplit
import re
import json
from config import Config
from app.authz import database_user_required, identity_owner_or_admin_required, owner_or_admin_required
from app.reference_filters import allowed_resource_type_ids, is_resource_type_allowed


def _save_upload_collision_safe(file_storage):
    """Save an uploaded file under a UUID-prefixed name so a later upload with
    the same original filename can never overwrite earlier bytes (which would
    silently invalidate the earlier file's stored checksum).

    Returns (stored_name, saved_path, file_url). Mirrors publication_edit._save_upload.
    """
    safe_name = secure_filename(file_storage.filename) or 'upload.bin'
    unique_name = f"{uuid.uuid4().hex[:12]}_{safe_name}"
    os.makedirs('uploads', exist_ok=True)
    saved_path = f'uploads/{unique_name}'
    file_storage.save(saved_path)
    base_url = (Config.APPLICATION_BASE_URL or '').rstrip('/')
    file_url = f'{base_url}/uploads/{unique_name}'
    return unique_name, saved_path, file_url


def _absolute_upload_url(value):
    """Normalize a /uploads URL to point at this server's UPLOADS_BASE_URL.

    - relative `/uploads/...` → prefixed with UPLOADS_BASE_URL
    - absolute URLs whose path is `/uploads/...` → host rewritten to UPLOADS_BASE_URL
    - everything else (external images, e.g. shutterstock) → returned unchanged

    UPLOADS_BASE_URL falls back to APPLICATION_BASE_URL when unset, so single-host
    deployments need no extra config. The dockerized deployment overrides
    UPLOADS_BASE_URL to point at KENET (where the upload files physically live).
    """
    if not value:
        return value
    base = (Config.UPLOADS_BASE_URL or Config.APPLICATION_BASE_URL or '').rstrip('/')
    if value.startswith(('http://', 'https://')):
        try:
            parts = urlsplit(value)
            if parts.path.startswith('/uploads/'):
                return f"{base}{parts.path}"
        except Exception:
            pass
        return value
    return f"{base}{value if value.startswith('/') else '/' + value}"


def _resolve_publication_avatar(pub):
    """Return publication.avatar normalised, with no owner-avatar fallback.

    The previous version fell back through user_account.avator / logo_url when
    publication.avatar was empty. That produced a wall of identical images on
    pages where many records shared the same owner (a single user's default
    profile pic stretched into every card). The card's image area is for the
    publication's own poster/avatar; when there isn't one, the frontend already
    shows a sensible DOCiD logo placeholder.
    """
    return _absolute_upload_url(pub.avatar) if pub.avatar else None


def _resolve_publication_poster(pub):
    """publication.publication_poster_url → resource_types.default_poster_url fallback."""
    if pub.publication_poster_url:
        return _absolute_upload_url(pub.publication_poster_url)
    resource_type = getattr(pub, 'resource_type', None)
    if resource_type and getattr(resource_type, 'default_poster_url', None):
        return resource_type.default_poster_url  # already a relative /assets/... path
    return None


def _parse_modified_since(raw_modified_since):
    """Parse the get-publications ``modified_since`` filter into a naive UTC datetime.

    Accepts ISO 8601 (``2026-10-06``, ``2026-10-06T08:00:00``, ``...Z`` or
    ``...+03:00``) or Unix seconds. Naive inputs are taken as UTC, matching how
    ``Publications.updated_at`` is stored. Raises ValueError on anything else.
    """
    raw_value = raw_modified_since.strip()
    if re.fullmatch(r'\d{9,11}', raw_value):
        return datetime.utcfromtimestamp(int(raw_value))
    parsed_value = datetime.fromisoformat(raw_value.replace('Z', '+00:00'))
    if parsed_value.tzinfo is not None:
        parsed_value = parsed_value.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed_value


def _utc_isoformat(naive_utc_datetime):
    """Serialise a naive-UTC DB timestamp with an explicit Z so clients don't read it as local time."""
    return naive_utc_datetime.isoformat() + 'Z' if naive_utc_datetime else None


def _parse_sync_cursor(raw_cursor):
    """Split a delta-sync cursor ("<changed_at ISO>|<publication id>") into (datetime, id)."""
    raw_changed_at, separator, raw_publication_id = raw_cursor.strip().rpartition('|')
    if not separator:
        raise ValueError('cursor must be "<changed_at>|<id>"')
    return _parse_modified_since(raw_changed_at), int(raw_publication_id)


NATIONAL_ID_IDENTIFIER_TYPE = 'national_id'


def _mask_national_id(raw_national_id):
    """Keep the first and last character, replace the middle with asterisks.

    Mirrors maskWithAsterisks() in frontend/src/components/MaskedNationalIdField.jsx
    so a masked value looks the same wherever it is rendered.
    """
    national_id = str(raw_national_id or '')
    if len(national_id) <= 2:
        return national_id
    return f"{national_id[0]}{'*' * (len(national_id) - 2)}{national_id[-1]}"


def _viewer_owns_publication(pub):
    """True when the caller presents a valid JWT belonging to the publication owner.

    Used on the public detail endpoints, which carry no auth decorator, so the
    token is optional and an anonymous caller is simply not the owner.
    """
    try:
        verify_jwt_in_request(optional=True)
        viewer_user_id = get_jwt_identity()
    except Exception:
        return False
    if viewer_user_id is None or pub is None:
        return False
    return str(viewer_user_id) == str(getattr(pub, 'user_id', None))


def _redact_national_ids(publication_dict, pub):
    """Mask national-ID creator identifiers unless the caller owns the publication.

    Masking in the UI alone is cosmetic - the raw number still reaches anyone who
    reads the network response - so the redaction has to happen server side.
    """
    if _viewer_owns_publication(pub):
        return publication_dict
    for creator in publication_dict.get('publication_creators') or []:
        identifier_type = (creator.get('identifier_type') or '').strip().lower()
        if identifier_type == NATIONAL_ID_IDENTIFIER_TYPE and creator.get('identifier'):
            creator['identifier'] = _mask_national_id(creator['identifier'])
            creator['identifier_masked'] = True
    return publication_dict


def _normalize_person_name(name):
    return ' '.join(str(name or '').split()).lower()


def _national_id_creator_countries(creators):
    """Resolve {creator.id: country} for national-ID creators.

    Country is not a publication_creators column; it lives only in the
    NationalIdResearcher registry, whose key is (national_id_number, country).
    Saving a creator upserts (number, submitted country), so a number registered
    in one country only resolves to it. A number registered in several countries
    is narrowed by the creator's name, and anything still ambiguous gets no
    country rather than a guess. Must run on raw ORM identifiers, before
    _redact_national_ids masks them.
    """
    national_id_creators = [
        creator for creator in (creators or [])
        if (getattr(creator, 'identifier_type', None) or '').strip().lower() == NATIONAL_ID_IDENTIFIER_TYPE
        and creator.identifier
    ]
    if not national_id_creators:
        return {}

    registry_rows = NationalIdResearcher.query.filter(
        NationalIdResearcher.national_id_number.in_({creator.identifier.strip() for creator in national_id_creators})
    ).all()
    registry_rows_by_number = {}
    for researcher in registry_rows:
        registry_rows_by_number.setdefault(researcher.national_id_number, []).append(researcher)

    country_by_creator_id = {}
    for creator in national_id_creators:
        candidate_rows = registry_rows_by_number.get(creator.identifier.strip(), [])
        matched_countries = {researcher.country for researcher in candidate_rows}
        if len(matched_countries) > 1:
            creator_display_name = _normalize_person_name(
                ' '.join(filter(None, [creator.given_name, creator.family_name]))
            )
            matched_countries = {
                researcher.country for researcher in candidate_rows
                if _normalize_person_name(researcher.name) == creator_display_name
            }
        if len(matched_countries) == 1:
            country_by_creator_id[creator.id] = next(iter(matched_countries))
    return country_by_creator_id


def _normalize_publication_dict(publication_dict, pub=None):
    """In-place rewrite of poster/avatar URLs on a detail-endpoint response dict.

    Idempotent: relative paths get expanded, absolute /uploads URLs get the host
    swapped to UPLOADS_BASE_URL, external images pass through unchanged. Falls
    back to resource_types.default_poster_url when the publication has no
    poster of its own and pub (the ORM object) was provided.
    """
    if 'publication_poster_url' in publication_dict:
        current = publication_dict.get('publication_poster_url')
        if not current and pub is not None:
            publication_dict['publication_poster_url'] = _resolve_publication_poster(pub)
        else:
            publication_dict['publication_poster_url'] = _absolute_upload_url(current)
    if 'avatar' in publication_dict:
        publication_dict['avatar'] = _absolute_upload_url(publication_dict.get('avatar'))
    return publication_dict

# from flasgger import Swagger

# Create logs directory if it doesn't exist
if not os.path.exists('logs'):
    os.makedirs('logs')

# Create file handler for publications.log with rotation
file_handler = RotatingFileHandler(
    'logs/publications.log',
    maxBytes=10485760,  # 10MB
    backupCount=10
)
file_handler.setLevel(logging.INFO)

# Create formatter and add it to handler
formatter = logging.Formatter(
    '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
file_handler.setFormatter(formatter)

# Create logger for this module
logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
logger.addHandler(file_handler)

# Also add console handler for development
console_handler = logging.StreamHandler()
console_handler.setLevel(logging.DEBUG)
console_handler.setFormatter(formatter)
logger.addHandler(console_handler)

publications_bp = Blueprint("publications", __name__, url_prefix="/api/v1/publications")

def clean_undefined_string(value):
    """Convert JavaScript 'undefined' strings to None"""
    if value and isinstance(value, str) and value.lower() == 'undefined':
        return None
    return value


def _read_file_dates_and_licenses():
    """
    Read every publication file's date and licence from a /publish or /version
    form (filesPublications[i][publication_date] and [license_id]), before
    anything is created.

    Both are optional: a depositor may leave a file unlicensed. When any file
    has a licence, rightsDeclaration must be true.
    Returns ({index: (date, precision, licence_or_None)}, None), or
    (None, error_response) naming the first invalid file ("Publication 2: ...").
    """
    values = {}
    index = 0
    while request.form.get(f'filesPublications[{index}][title]') is not None:
        try:
            date_value, precision = parse_publication_date_input(
                request.form.get(f'filesPublications[{index}][publication_date]'))
            licence = resolve_license_input(request.form.get(f'filesPublications[{index}][license_id]'))
        except ValueError as e:
            return None, (jsonify({'message': f'Publication {index + 1}: {e}'}), 400)
        values[index] = (date_value, precision, licence)
        index += 1
    if _licensed_files(values) and not is_rights_declared(request.form.get('rightsDeclaration')):
        return None, (jsonify({'message': RIGHTS_DECLARATION_REQUIRED_MESSAGE}), 400)
    return values, None


def _read_new_location(resource_type_obj):
    """
    Read location[...] from a /publish or /version form, before anything is
    created. A Physical Facility must have one; other types may.
    Returns (column values or None, None) or (None, error_response).
    """
    _provided, values, error = read_location_form(request.form)
    if error:
        return None, (jsonify({'message': error}), 400)
    if values is None and requires_location(resource_type_obj):
        return None, (jsonify({'message': LOCATION_REQUIRED_MESSAGE}), 400)
    return values, None


def _licensed_files(file_values):
    """{1-based form position: licence} for the files given a licence."""
    return {index + 1: values[2] for index, values in file_values.items() if values[2] is not None}


def _file_columns(file_values):
    """Model columns for one file from _read_file_dates_and_licenses."""
    date_value, precision, licence = file_values
    return {
        'publication_date': date_value,
        'publication_date_precision': precision,
        'license_id': licence.id if licence else None,
    }


def _add_rights_declaration(publication_id, user_id, record):
    """Queue the RIGHTS_DECLARED audit row; it commits with the rest of the request."""
    db.session.add(PublicationAuditTrail(
        publication_id=publication_id,
        user_id=user_id,
        action='RIGHTS_DECLARED',
        field_name='license',
        new_value=record,
        ip_address=request.environ.get('HTTP_X_REAL_IP', request.remote_addr),
        user_agent=request.headers.get('User-Agent', ''),
    ))


_REAL_DOI_RE = re.compile(r'^10\.\d+/')


def coerce_real_doi(raw):
    """
    Accept a real CrossRef/DataCite DOI (`10.xxxx/...`); reject DOCiD Handles
    (`20.500.14351/...`) and other non-DOI strings.

    Returns the bare-DOI form (URL prefix stripped) or None. Logs a warning when
    a Handle-shaped value is submitted in the doi field — that indicates a
    legacy caller still confusing the two columns.
    """
    if not raw or not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    bare = re.sub(r'^https?://(dx\.)?doi\.org/', '', stripped, flags=re.IGNORECASE)
    if _REAL_DOI_RE.match(bare):
        return bare
    if bare.startswith('20.'):
        logger.warning(
            "Rejected DOCiD Handle submitted in 'doi' field — Publications.doi is reserved for real CrossRef/DataCite DOIs. Value=%r",
            stripped[:80],
        )
    return None


def _build_rrid_cache(rrid_values):
    """Return a {rrid_string: metadata_dict} lookup built in a single bulk query.

    Searches across all entities — DocidRrid is used as a metadata cache so any
    record with the same RRID string has equivalent SciCrunch metadata regardless
    of which entity resolved it. Prefers rows that have rrid_name populated.

    For any RRIDs not yet in the DB, performs lazy resolution via SciCrunch and
    saves the result so subsequent requests are served from the DB cache.
    Returns an empty dict when no RRIDs are provided or none are found.
    """
    unique_rrids = [r for r in set(rrid_values) if r]
    if not unique_rrids:
        return {}

    cache = {}
    found_rrids = set()
    for record in DocidRrid.query.filter(DocidRrid.rrid.in_(unique_rrids)).all():
        if record.rrid not in cache or record.rrid_name:
            cache[record.rrid] = {
                'rrid_name': record.rrid_name,
                'rrid_description': record.rrid_description,
                'rrid_resource_type': record.rrid_resource_type,
                'rrid_url': record.rrid_url,
            }
        # Only treat as a valid cache hit if name is populated;
        # empty-name records were cached by a broken normalizer and
        # should be re-resolved on the next request.
        if record.rrid_name:
            found_rrids.add(record.rrid)

    # Lazy-resolve any RRIDs that have no DB record yet (e.g. doc/org RRIDs entered
    # as plain strings without going through the RRID form resolution flow).
    missing_rrids = [r for r in unique_rrids if r not in found_rrids]
    if missing_rrids:
        from app.service_scicrunch import resolve_rrid as _resolve_rrid
        for rrid_str in missing_rrids:
            try:
                resolved_result, resolve_error = _resolve_rrid(rrid_str)
                if resolve_error is None and resolved_result:
                    metadata = resolved_result.get('resolved', {})
                    new_record = DocidRrid(
                        entity_type='publication',
                        entity_id=0,  # sentinel: global metadata cache entry
                        rrid=rrid_str,
                        rrid_name=metadata.get('name'),
                        rrid_description=metadata.get('description'),
                        rrid_resource_type=metadata.get('resource_type'),
                        rrid_url=metadata.get('url'),
                        resolved_json=metadata,
                        last_resolved_at=datetime.utcnow(),
                    )
                    db.session.add(new_record)
                    db.session.commit()
                    cache[rrid_str] = {
                        'rrid_name': metadata.get('name'),
                        'rrid_description': metadata.get('description'),
                        'rrid_resource_type': metadata.get('resource_type'),
                        'rrid_url': metadata.get('url'),
                    }
                    logger.info(f"Lazy-resolved and cached RRID {rrid_str}")
            except Exception as exc:
                db.session.rollback()
                logger.warning(f"Failed to lazy-resolve RRID {rrid_str}: {exc}")

    return cache

@publications_bp.route('/get-list-resource-types', methods=['GET'])
@jwt_required(optional=True)
def get_resource_types():

    """
    Fetches publications resource-types, filtered to the caller's account category.

    Auth is optional. Anonymous callers, callers with no account category, and
    callers whose category is not restricted receive the full list. A caller whose
    account category is restricted receives ONLY the resource types mapped to that
    category (an allowlist) — which may legitimately be an empty list (200 []).
    ---
    tags:
      - Publications
    responses:
      200:
        description: List of resource-types (possibly filtered / empty)
        schema:
          type: array
          items:
            type: object
            # ... properties of a resource-types object ...
      500:
        description: Internal server error
    """

    try:
        # Resolve the caller (if any). A supplied-but-invalid/expired token is
        # already rejected by flask-jwt-extended before we get here; a None
        # identity simply means anonymous.
        user = None
        identity = get_jwt_identity()
        if identity is not None:
            try:
                user = db.session.get(UserAccount, int(identity))
            except (TypeError, ValueError):
                user = None

        # Genuine "not found" only when the base table is empty.
        if ResourceTypes.query.count() == 0:
            return jsonify({'message': 'No matching resource types found'}), 404

        allowed_ids = allowed_resource_type_ids(user)
        query = ResourceTypes.query
        if allowed_ids is not None:
            # Restricted account: whitelist only (may yield an empty list -> 200 []).
            if not allowed_ids:
                return jsonify([])
            query = query.filter(ResourceTypes.id.in_(allowed_ids))

        data = query.all()
        data_list = [{'resource_type': row.resource_type, 'id': row.id} for row in data]
        return jsonify(data_list)
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@publications_bp.route('/get-list-facility-types', methods=['GET'])
def get_facility_types():
    """
    Facility types for a DOCiD's location (location[facility_type]).

    A provisional controlled vocabulary; a more specific label from a source
    registry goes in location[source_facility_type].
    ---
    tags:
      - Publications
    responses:
      200:
        description: List of {code, label}
    """
    return jsonify([{'code': code, 'label': label} for code, label in FACILITY_TYPES]), 200


@publications_bp.route('/get-list-funder-types', methods=['GET'])
# @jwt_required()
def get_funder_types():

    """
    Fetches all publications funder-types
    ---
    tags:
      - Publications
    responses:
      200:
        description: List of all funder-types
        schema:
          type: array
          items:
            type: object
            # ... properties of a funder-types object ...
      500:
        description: Internal server error
    """

    try:
        data = FunderTypes.query.all()
        if len(data) == 0:
            return jsonify({'message': 'No matching funder types found'}), 404
        data_list = [{ 'funder_type_name': row.funder_type_name, 'id': row.id} for row in data]
        return jsonify(data_list)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@publications_bp.route('/get-list-creators-roles', methods=['GET'])
# @jwt_required()
def get_creators_roles():

    """
    Fetches all publications  Creators & Organization creators-roles
    ---
    tags:
      - Publications
    responses:
      200:
        description: List of all  Creators & Organization creators-roles
        schema:
          type: array
          items:
            type: object
            # ... properties of a  Creators & Organization creators-roles object ...
      500:
        description: Internal server error
    """

    try:
        data = CreatorsRoles.query.all()
        if len(data) == 0:
            return jsonify({'message': 'No matching creators roles found'}), 404
        data_list = [{ 'role_id': row.role_id, 'role_name': row.role_name } for row in data]
        return jsonify(data_list)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@publications_bp.route('/get-list-creators-identifiers', methods=['GET'])
# @jwt_required()
def get_creators_identifiers():

    """
    Fetches all publications  Creators & identifiers
    ---
    tags:
      - Publications
    responses:
      200:
        description: List of all  Creators & identifiers
        schema:
          type: array
          items:
            type: object
            # ... properties of a  Creators identifiers object ...
      500:
        description: Internal server error
    """

    try:
        data = creatorsIdentifiers.query.all()
        if len(data) == 0:
            return jsonify({'message': 'No matching creators identifiers found'}), 404
        data_list = [{ 'id': row.id, 'identifier_name': row.identifier_name } for row in data]
        return jsonify(data_list)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@publications_bp.route('/get-list-identifier-types', methods=['GET'])
# @jwt_required()
def get_identifier_types():

    """
    Fetches all publications identifier-types
    ---
    tags:
      - Publications
    responses:
      200:
        description: List of all identifier-types
        schema:
          type: array
          items:
            type: object
            # ... properties of a identifier-types object ...
      500:
        description: Internal server error
    """

    try:
        data = PublicationIdentifierTypes.query.all()
        if len(data) == 0:
            return jsonify({'message': 'No matching identifier type found'}), 404
        data_list = [{ 'identifier_type_name': row.identifier_type_name, 'id': row.id} for row in data]
        return jsonify(data_list)
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@publications_bp.route('/get-list-publication-types', methods=['GET'])
# @jwt_required()
def get_publication_types():

    """
    Fetches all publications publication-types
    ---
    tags:
      - Publications
    responses:
      200:
        description: List of all publication-types
        schema:
          type: array
          items:
            type: object
            # ... properties of a publication-types object ...
      500:
        description: Internal server error
    """

    try:
        data = PublicationTypes.query.all()
        if len(data) == 0:
            return jsonify({'message': 'No matching publication type found'}), 404
        data_list = [{ 'publication_type_name': row.publication_type_name, 'id': row.id} for row in data]
        return jsonify(data_list)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@publications_bp.route('/get-list-licenses', methods=['GET'])
def get_licenses():
    """
    The licences a depositor can choose, and the rights declaration they confirm
    ---
    tags:
      - Publications
    description: >
      Licences in the order to offer them for each publication file, with what
      each permits, plus the exact rights-declaration wording to show next to
      the confirmation box. Send a licence's `id` (or `code`) as a file's
      `license_id`. No licence is preselected. Licences kept only to match
      other sources are not listed.
    responses:
      200:
        description: Selectable licences and the rights declaration
        schema:
          type: object
          properties:
            licenses:
              type: array
              items:
                type: object
                properties:
                  id: {type: integer}
                  code: {type: string, example: CC-BY-4.0}
                  short_name: {type: string, example: CC BY 4.0}
                  name: {type: string}
                  url: {type: string}
                  requires_attribution: {type: boolean}
                  allows_commercial: {type: boolean}
                  allows_adaptations: {type: boolean}
                  share_alike: {type: boolean}
            rights_declaration:
              type: object
              properties:
                version: {type: string, example: decl-v1}
                text: {type: string}
    """
    licences = Licenses.query.filter_by(is_selectable=True).order_by(Licenses.sort_order).all()
    return jsonify({
        'licenses': [license_details(licence) for licence in licences],
        'rights_declaration': {'version': RIGHTS_DECLARATION_VERSION, 'text': RIGHTS_DECLARATION_TEXT},
    }), 200


@publications_bp.route('/get-publications/<title>', methods=['GET'])
# @jwt_required()
def get_publications_title(title):
    """
    Fetches publications containing the specified title in their data.

    ---
    tags:
      - Publications
    parameters:
      - in: path
        name: title
        type: string
        required: true
        description: The title or partial title to search for in the publication data.
    responses:
      200:
        description: List of matching publications
        schema:
          type: array
          items:
            type: object
            properties:
              id:
                type: integer
                description: The publication ID
              data:
                type: object  # Replace with actual data type if known
                description: The publication data in JSON format
      404:
        description: No publications found matching the search term
      500:
        description: Internal server error
    """
    try:
        # Search for publications containing the specified title
        data = Publications.query.filter(Publications.document_title.ilike(f"%{title}%")).all()
        if len(data) == 0:
            return jsonify({'message': 'No matching records found'}), 404
        # Prepare the response data
        data_list = [{'id': item.id, 'data': item.form_data} for item in data]
        return jsonify(data_list)
    except Exception as e:
        return jsonify({'error': str(e)}), 500
      

@publications_bp.route('/get-publications', methods=['GET'])
def get_all_publications():
    """
    Fetches all publications with pagination and optional filtering by resource type.
    ---
    tags:
      - Publications
    parameters:
      - in: query
        name: page
        type: integer
        description: Page number to retrieve (default is 1)
      - in: query
        name: page_size
        type: integer
        description: Number of publications per page (default is 10)
      - in: query
        name: resource_type_id
        type: integer
        description: Filter publications by associated resource type ID
      - in: query
        name: sort
        type: string
        description: >
          Sorting criteria ("published", "title", "id" or "updated_at").
          Default is "published", or "updated_at" when modified_since is set.
          "published" is when the record was created in DOCiD.
      - in: query
        name: order
        type: string
        description: Sorting order ("asc" for ascending, "desc" for descending). Default is "desc", or "asc" when modified_since is set.
      - in: query
        name: modified_since
        type: string
        description: >
          Delta sync. ISO 8601 date/datetime (UTC if no offset) or Unix seconds.
          Returns publications created, edited or retired at or after this time,
          always ordered by (changed_at, id) ascending; sort/order are ignored.
          Retired publications are returned as tombstones
          ({id, docid, deleted: true, deleted_at, changed_at}) so mirrors can
          drop them. resource_type_counts and account_type_counts are not
          computed in this mode.
      - in: query
        name: cursor
        type: string
        description: >
          Delta sync only. Pass back next_cursor from the previous response to
          fetch the next page; page is ignored in delta mode, because offsets
          skip rows edited mid-sync while the cursor re-sends them. next_cursor
          is null on the last page; keep the last changed_at seen as the next
          modified_since.
    responses:
      200:
        description: List of publications (with optional filters, pagination, and sorting)
        schema:
          type: object
          properties:
            data:
              type: array
              items:
                type: object
                properties:
                  id:
                    type: integer
                  title:
                    type: string
                  description:
                    type: string
                  resource_type_id:
                    type: integer
                  user_id:
                    type: integer
                  created_at:
                    type: string
                    description: When the record was created in DOCiD (ISO 8601, UTC).
                  published:
                    type: integer
                    description: Deprecated, use created_at. Record creation time as Unix seconds.
                  published_isoformat:
                    type: string
                    description: Deprecated, use created_at.
            pagination:
              type: object
              properties:
                total:
                  type: integer
                page:
                  type: integer
                page_size:
                  type: integer
                total_pages:
                  type: integer
      400:
        description: Bad request
      500:
        description: Internal server error
    """
    try:
        # Resolve optional JWT identity; tolerate expired/invalid tokens by falling back to anonymous.
        # Cast to int because flask-jwt-extended stores identity as a string in the JWT,
        # which won't compare against integer Publications.user_id reliably.
        current_user_id = None
        try:
            verify_jwt_in_request(optional=True)
            identity = get_jwt_identity()
            if identity is not None:
                current_user_id = int(identity)
        except Exception:
            current_user_id = None

        # Default pagination parameters
        page = int(request.args.get('page', 1))
        page_size = int(request.args.get('page_size', 10))

        if page <= 0 or page_size <= 0:
            return jsonify({'message': 'page and page_size must be positive integers'}), 400

        # Optional search by field (all, title, author, institution, keywords)
        search_term = request.args.get('search', '').strip()
        search_field = request.args.get('search_field', 'all').strip().lower()

        # Optional filter by account type (individual, institutional)
        account_type_filter = request.args.get('account_type', '').strip()

        # Optional filter by resource_type_id (supports multiple values)
        resource_type_ids = request.args.getlist('resource_type_id')

        # Optional delta-sync filter: only publications changed at/after this time
        raw_modified_since = request.args.get('modified_since', '').strip()
        modified_since = None
        if raw_modified_since:
            try:
                modified_since = _parse_modified_since(raw_modified_since)
            except (ValueError, OverflowError, OSError):
                return jsonify({'message': 'Invalid modified_since (use ISO 8601, e.g. 2026-10-06T08:00:00Z, or Unix seconds)'}), 400
        is_delta_sync = modified_since is not None

        # Keyset cursor for delta sync: resume strictly after the last row seen.
        # Unlike page offsets, rows edited mid-sync move past the cursor and are
        # re-sent rather than shifting earlier rows out of view.
        raw_sync_cursor = request.args.get('cursor', '').strip()
        sync_cursor = None
        if raw_sync_cursor:
            if not is_delta_sync:
                return jsonify({'message': 'cursor requires modified_since'}), 400
            try:
                sync_cursor = _parse_sync_cursor(raw_sync_cursor)
            except (ValueError, OverflowError, OSError):
                return jsonify({'message': 'Invalid cursor (pass back next_cursor unchanged)'}), 400

        # Sorting parameters. Delta sync always walks oldest change first (then
        # id) so checkpoints and cursors can never skip a row; sort/order are ignored.
        sort_field = 'updated_at' if is_delta_sync else request.args.get('sort', 'published')
        order = 'asc' if is_delta_sync else request.args.get('order', 'desc')

        # Validate sort order
        if order not in ['asc', 'desc']:
            return jsonify({'message': 'Invalid order parameter (must be "asc" or "desc")'}), 400

        # Validate and set sort field
        valid_sort_fields = ['published', 'title', 'id', 'updated_at']
        if sort_field not in valid_sort_fields:
            return jsonify({'message': f'Invalid sort field (must be one of {valid_sort_fields})'}), 400

        # Validate search field
        valid_search_fields = ['all', 'title', 'author', 'institution', 'keywords']
        if search_field not in valid_search_fields:
            return jsonify({'message': f'Invalid search_field (must be one of {valid_search_fields})'}), 400

        # Rows that predate updated_at tracking fall back to their publish time.
        last_changed_at = func.coalesce(Publications.updated_at, Publications.published)

        # Build the query using the Publications model
        if is_delta_sync:
            # Delta sync keeps retired rows (serialised as tombstones below) so
            # mirrors learn about retirements instead of silently keeping them.
            query = Publications.query.filter(last_changed_at >= modified_since)
        else:
            # Soft-delete: exclude retired (tombstoned) records from every list response.
            query = Publications.query.filter(Publications.deleted_at.is_(None))
        if current_user_id is not None:
            query = query.filter(Publications.user_id == current_user_id)
        needs_distinct = False

        # Apply search filter based on selected field
        if search_term:
            if search_field == 'title':
                query = query.filter(Publications.document_title.ilike(f'%{search_term}%'))

            elif search_field == 'author':
                query = query.join(PublicationCreators).filter(
                    or_(
                        PublicationCreators.given_name.ilike(f'%{search_term}%'),
                        PublicationCreators.family_name.ilike(f'%{search_term}%'),
                        func.concat(PublicationCreators.given_name, ' ', PublicationCreators.family_name).ilike(f'%{search_term}%')
                    )
                )
                needs_distinct = True

            elif search_field == 'institution':
                query = query.outerjoin(PublicationOrganization).filter(
                    or_(
                        PublicationOrganization.name.ilike(f'%{search_term}%'),
                        Publications.owner.ilike(f'%{search_term}%')
                    )
                )
                needs_distinct = True

            elif search_field == 'keywords':
                query = query.filter(Publications.document_description.ilike(f'%{search_term}%'))

            elif search_field == 'all':
                query = query.outerjoin(PublicationCreators).outerjoin(PublicationOrganization).filter(
                    or_(
                        Publications.document_title.ilike(f'%{search_term}%'),
                        Publications.document_description.ilike(f'%{search_term}%'),
                        Publications.owner.ilike(f'%{search_term}%'),
                        PublicationCreators.given_name.ilike(f'%{search_term}%'),
                        PublicationCreators.family_name.ilike(f'%{search_term}%'),
                        PublicationOrganization.name.ilike(f'%{search_term}%')
                    )
                )
                needs_distinct = True

        # Apply account type filter (individual vs institutional)
        if account_type_filter:
            query = query.join(UserAccount, Publications.user_id == UserAccount.user_id).join(
                AccountTypes, UserAccount.account_type_id == AccountTypes.id
            ).filter(AccountTypes.account_type_name.ilike(account_type_filter))

        # Compute resource type counts (after search filter, before resource_type filter).
        # Skipped for delta sync: sync clients don't use facets and the GROUP BY
        # is the most expensive part of each page.
        if is_delta_sync:
            resource_type_counts = {}
        else:
            if needs_distinct:
                count_query = query.with_entities(
                    Publications.resource_type_id, func.count(func.distinct(Publications.id))
                ).group_by(Publications.resource_type_id)
            else:
                count_query = query.with_entities(
                    Publications.resource_type_id, func.count(Publications.id)
                ).group_by(Publications.resource_type_id)
            resource_type_counts = {str(rt_id): count for rt_id, count in count_query.all()}

        # Apply resource type filter
        if resource_type_ids:
            try:
                resource_type_ids = [int(rt) for rt in resource_type_ids]
                query = query.filter(Publications.resource_type_id.in_(resource_type_ids))
            except ValueError:
                return jsonify({'message': 'Invalid resource_type_id (must be an integer)'}), 400

        # Apply sorting. id is a tiebreaker so rows sharing a timestamp keep a
        # stable order across pages (bulk imports share updated_at values).
        # The API's sort names are not all column names ("title" is document_title).
        sort_column = {
            'published': Publications.published,
            'title': Publications.document_title,
            'id': Publications.id,
            'updated_at': last_changed_at,
        }[sort_field]
        tiebreak_column = Publications.id
        if order == 'desc':
            sort_column = desc(sort_column)
            tiebreak_column = desc(tiebreak_column)

        # Apply sorting and pagination
        offset = (page - 1) * page_size
        if needs_distinct:
            # Use subquery to get distinct publication IDs first, then fetch full objects
            distinct_ids_query = query.with_entities(Publications.id).distinct()
            query = Publications.query.filter(Publications.id.in_(distinct_ids_query))
            if current_user_id is not None:
                query = query.filter(Publications.user_id == current_user_id)

        # Count before the cursor filter so total reflects the whole delta window.
        total_publications = query.count()
        page_query = query
        fetch_size = page_size
        if is_delta_sync:
            # Delta sync pages only by cursor (page is ignored): offsets skip rows
            # when a row on an earlier page is edited mid-sync. One extra row
            # tells us whether a next page exists.
            offset = 0
            fetch_size = page_size + 1
            if sync_cursor is not None:
                cursor_changed_at, cursor_publication_id = sync_cursor
                page_query = page_query.filter(or_(
                    last_changed_at > cursor_changed_at,
                    and_(last_changed_at == cursor_changed_at, Publications.id > cursor_publication_id),
                ))

        publications = (
            page_query.order_by(sort_column, tiebreak_column)
            .limit(fetch_size)
            .offset(offset)
            .all()
        )
        has_more_delta_rows = is_delta_sync and len(publications) > page_size
        publications = publications[:page_size]

        # See module-level _absolute_upload_url / _resolve_publication_avatar for
        # the URL normalization rules and per-host UPLOADS_BASE_URL override.
        data_list = [
            {
                # Retired publication in a delta-sync page: identity and timing only.
                'id': pub.id,
                'docid': pub.document_docid,
                'deleted': True,
                'deleted_at': _utc_isoformat(pub.deleted_at),
                'changed_at': _utc_isoformat(pub.updated_at or pub.published),
            }
            if pub.deleted_at is not None else
            {
                'id': pub.id,
                'title': pub.document_title,
                'description': pub.document_description,
                'resource_type_id': pub.resource_type_id,
                'user_id': pub.user_id,
                'publication_poster_url': _resolve_publication_poster(pub),
                'docid': pub.document_docid,
                'doi': pub.doi,
                'owner': pub.owner,
                'avatar': _resolve_publication_avatar(pub),
                # When the record was created in DOCiD.
                'created_at': created_at_of(pub),
                # Deprecated: same instant as created_at; kept until the frontend switches.
                'published_isoformat': pub.published.isoformat() if pub.published else None,
                'published': int(pub.published.timestamp()) if pub.published else None,  # Converted to Unix timestamp
                'account_type_name': pub.user_account.account_type.account_type_name if pub.user_account and pub.user_account.account_type else None,
                # Effective change time (falls back to published for rows that
                # predate updated_at tracking); delta-sync clients checkpoint on it.
                'changed_at': _utc_isoformat(pub.updated_at or pub.published),
                'deleted': False,
            }
            for pub in publications
        ]

        # Pagination metadata
        pagination = {
            'total': total_publications,
            'page': page,
            'page_size': page_size,
            'total_pages': (total_publications + page_size - 1) // page_size
        }

        if is_delta_sync:
            # A full page means there may be more: hand back the last row's position.
            next_cursor = None
            if has_more_delta_rows:
                last_publication = publications[-1]
                last_changed = last_publication.updated_at or last_publication.published
                next_cursor = f"{_utc_isoformat(last_changed)}|{last_publication.id}"
            return jsonify({
                'data': data_list,
                'pagination': pagination,
                'modified_since': _utc_isoformat(modified_since),
                'next_cursor': next_cursor,
                'resource_type_counts': resource_type_counts,
                'account_type_counts': {}
            }), 200

        # Compute account type counts (individual vs institutional)
        # Use OUTER JOIN to AccountTypes so users without account_type_id are included
        account_type_count_query = db.session.query(
            func.coalesce(AccountTypes.account_type_name, 'Unspecified'),
            func.count(func.distinct(Publications.id))
        ).select_from(Publications).join(
            UserAccount, Publications.user_id == UserAccount.user_id
        ).outerjoin(
            AccountTypes, UserAccount.account_type_id == AccountTypes.id
        ).filter(Publications.deleted_at.is_(None))  # exclude soft-deleted/retired
        if current_user_id is not None:
            account_type_count_query = account_type_count_query.filter(Publications.user_id == current_user_id)
        # Apply same search filters for accurate counts
        if search_term:
            if search_field == 'title':
                account_type_count_query = account_type_count_query.filter(Publications.document_title.ilike(f'%{search_term}%'))
            elif search_field == 'author':
                account_type_count_query = account_type_count_query.outerjoin(PublicationCreators).filter(
                    or_(
                        PublicationCreators.given_name.ilike(f'%{search_term}%'),
                        PublicationCreators.family_name.ilike(f'%{search_term}%'),
                        func.concat(PublicationCreators.given_name, ' ', PublicationCreators.family_name).ilike(f'%{search_term}%')
                    )
                )
            elif search_field == 'institution':
                account_type_count_query = account_type_count_query.outerjoin(PublicationOrganization).filter(
                    or_(
                        PublicationOrganization.name.ilike(f'%{search_term}%'),
                        Publications.owner.ilike(f'%{search_term}%')
                    )
                )
            elif search_field == 'keywords':
                account_type_count_query = account_type_count_query.filter(Publications.document_description.ilike(f'%{search_term}%'))
            elif search_field == 'all':
                account_type_count_query = account_type_count_query.outerjoin(PublicationCreators).outerjoin(PublicationOrganization).filter(
                    or_(
                        Publications.document_title.ilike(f'%{search_term}%'),
                        Publications.document_description.ilike(f'%{search_term}%'),
                        Publications.owner.ilike(f'%{search_term}%'),
                        PublicationCreators.given_name.ilike(f'%{search_term}%'),
                        PublicationCreators.family_name.ilike(f'%{search_term}%'),
                        PublicationOrganization.name.ilike(f'%{search_term}%')
                    )
                )
        if resource_type_ids:
            account_type_count_query = account_type_count_query.filter(Publications.resource_type_id.in_(resource_type_ids))
        account_type_counts = {
            name: count for name, count in
            account_type_count_query.group_by(func.coalesce(AccountTypes.account_type_name, 'Unspecified')).all()
        }

        return jsonify({
            'data': data_list,
            'pagination': pagination,
            'resource_type_counts': resource_type_counts,
            'account_type_counts': account_type_counts
        }), 200

    except ValueError:
        return jsonify({'message': 'Invalid pagination parameters (must be integers)'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@publications_bp.route('/get-publication/<int:publication_id>', methods=['GET'])
def get_publication(publication_id):
    """
    Fetches a specific publication by its ID along with related tables.
    Can be optionally filtered by user_id.

    ---
    tags:
      - Publications
    parameters:
      - in: path
        name: publication_id
        type: integer
        required: true
        description: The unique identifier of the publication to retrieve.
      - in: query
        name: user_id
        type: integer
        required: false
        description: Filter publication by user ID. If provided, will check if the publication belongs to this user.
      - in: query
        name: type
        type: string
        required: false
        description: The format of the response, either "json" or "xml". Default is "json".
    responses:
      200:
        description: Publication details
      404:
        description: Publication not found
      403:
        description: Forbidden - publication doesn't belong to the specified user
      500:
        description: Internal server error
    """
    try:
        logger.info(f"get_publication called with publication_id={publication_id}")
        
        # Get user_id filter if provided
        user_id_str = request.args.get('user_id')
        user_id = None
        
        if user_id_str is not None:
            try:
                user_id = int(user_id_str)
                logger.info(f"User ID filter provided: {user_id}")
            except ValueError:
                logger.warning(f"Invalid user_id format: {user_id_str}")
                return jsonify({'message': 'Invalid user_id format (must be an integer)'}), 400

        # First check if the publication exists
        publication = Publications.query.filter_by(id=publication_id).first()
        if not publication:
            logger.warning(f"Publication not found with ID: {publication_id}")
            return jsonify({'message': 'Publication not found'}), 404

        # Retired DOCiDs: return the tombstone DTO (200) so the minted handle
        # keeps resolving. No metadata, no children.
        if publication.deleted_at is not None:
            return jsonify(_tombstone_dto(publication)), 200

        # Apply user_id filter if provided
        if user_id is not None:
            if publication.user_id != user_id:
                logger.warning(f"Access denied: Publication {publication_id} does not belong to user {user_id}")
                return jsonify({'message': 'Access denied: Publication does not belong to the specified user'}), 403
            else:
                logger.info(f"User {user_id} has access to publication {publication_id}")
        else:
            logger.info(f"No user_id filter provided, showing publication {publication_id} to anyone")
            
        # Now fetch the publication with all its related data
        data = Publications.query \
            .options(
                db.joinedload(Publications.publications_files),
                db.joinedload(Publications.publication_documents),
                db.joinedload(Publications.publication_creators),
                db.joinedload(Publications.publication_organizations),
                db.joinedload(Publications.publication_funders),
                db.joinedload(Publications.publication_projects)
            ) \
            .filter_by(id=publication_id) \
            .first()
            
        # If data is None at this point, something went wrong
        if data is None:
            logger.error(f"Publication data with ID {publication_id} couldn't be loaded with relations")
            return jsonify({'message': 'Error loading publication data'}), 500

        # Create a dictionary for the main publication data
        publication_dict = {}
        desired_fields = ['id', 'document_title', 'document_description', 'document_docid',
                          'resource_type_id', 'user_id', 'avatar', 'owner', 'collection_name',
                          'publication_poster_url', 'doi', 'published', 'handle_url',
                          'citation_count', 'influential_citation_count',
                          'open_access_status', 'open_access_url',
                          'openalex_id', 'openalex_topics',
                          'semantic_scholar_id', 'openaire_id',
                          'abstract_text']

        # Log publication details
        logger.info(f"Fetching publication details for ID: {publication_id}, User ID: {getattr(data, 'user_id', 'unknown')}")
        
        for field in desired_fields:
            if hasattr(data, field):
                # Special handling for datetime fields
                if field == 'published' and getattr(data, field):
                    publication_dict[field] = int(getattr(data, field).timestamp())
                else:
                    publication_dict[field] = getattr(data, field)

        # `published` above is the record's creation time in DOCiD (deprecated
        # key); created_at is the same instant as ISO 8601.
        publication_dict['created_at'] = created_at_of(data)

        # Add related data
        publication_dict['publications_files'] = [
            {
                'id': file.id,
                'title': file.title,
                'description': file.description,
                'publication_type_id': file.publication_type_id,
                'file_name': file.file_name,
                'file_type': file.file_type,
                'file_url': file.file_url,
                'identifier': file.identifier,
                'generated_identifier': file.generated_identifier,
                # This file's own publication date and licence; null when unknown.
                'publication_date': publication_date_of(file),
                'license': license_summary(file.license),
            } for file in data.publications_files
        ]

        _rrid_cache = _build_rrid_cache(
            [getattr(doc, 'rrid', None) for doc in data.publication_documents] +
            [getattr(org, 'rrid', None) for org in data.publication_organizations]
        )

        publication_dict['publication_documents'] = [
            {
                'id': doc.id,
                'title': doc.title,
                'description': doc.description,
                'publication_type': doc.publication_type_id,
                'file_url': doc.file_url,
                'identifier': doc.identifier_type_id,
                'generated_identifier': doc.generated_identifier,
                'rrid': getattr(doc, 'rrid', None),
                **(_rrid_cache.get(doc.rrid) or {} if doc.rrid else {})
            } for doc in data.publication_documents
        ]

        national_id_country_by_creator_id = _national_id_creator_countries(data.publication_creators)
        publication_dict['publication_creators'] = [
            {
                'id': creator.id,
                'family_name': creator.family_name,
                'given_name': creator.given_name,
                'identifier': creator.identifier,
                'role': creator.role_id,
                'identifier_type': getattr(creator, 'identifier_type', None),
                'affiliation': creator.affiliation,
                'country': national_id_country_by_creator_id.get(creator.id),
            } for creator in data.publication_creators
        ]

        publication_dict['publication_organizations'] = [
            {
                'id': org.id,
                'name': org.name,
                'type': org.type,
                'other_name': org.other_name,
                'country': org.country,
                'identifier': org.identifier,
                'identifier_type': org.identifier_type,
                'ringgold_id': getattr(org, 'ringgold_id', None),
                'isni': getattr(org, 'isni', None),
                'rrid': getattr(org, 'rrid', None),
                **(_rrid_cache.get(org.rrid) or {} if org.rrid else {})
            } for org in data.publication_organizations
        ]

        publication_dict['research_resources'] = [
            {
                'id': r.id,
                'rrid': r.rrid,
                'rrid_name': r.rrid_name,
                'rrid_description': r.rrid_description,
                'rrid_resource_type': r.rrid_resource_type,
                'rrid_url': r.rrid_url,
            }
            for r in DocidRrid.get_rrids_for_entity('publication', data.id)
        ]

        publication_dict['publication_funders'] = [
            {
                'id': funder.id,
                'name': funder.name,
                'type': funder.type,
                'funder_type': funder.funder_type_id,
                'other_name': funder.other_name,
                'country': funder.country,
                # The new-version page copies the funder's ROR from here
                'identifier': funder.identifier,
                'identifier_type': funder.identifier_type
            } for funder in data.publication_funders
        ]

        publication_dict['publication_projects'] = [
            {
                'id': project.id,
                'title': project.title,
                'raid_id': project.raid_id,
                'description': project.description,
                'identifier': project.identifier,
                'identifier_type': project.identifier_type
            } for project in data.publication_projects
        ]

        # Normalize /uploads URLs to this server's UPLOADS_BASE_URL
        # (see module-level _normalize_publication_dict for the rules).
        _normalize_publication_dict(publication_dict, pub=data)
        publication_dict['location'] = location_to_dict(data.location)
        _redact_national_ids(publication_dict, pub=data)
        publication_dict['repository_status'] = _repository_status_dto(data)

        # Determine response format
        response_type = request.args.get('type', 'json').lower()

        if response_type == 'xml':
            # Convert the dictionary to XML
            root = ET.Element("publication")
            for key, value in publication_dict.items():
                if isinstance(value, list):
                    list_root = ET.SubElement(root, key)
                    for item in value:
                        item_root = ET.SubElement(list_root, "item")
                        for k, v in item.items():
                            ET.SubElement(item_root, k).text = str(v)
                elif isinstance(value, dict):
                    dict_root = ET.SubElement(root, key)
                    for k, v in value.items():
                        ET.SubElement(dict_root, k).text = '' if v is None else str(v)
                else:
                    ET.SubElement(root, key).text = str(value)

            xml_response = ET.tostring(root, encoding='utf-8')
            return Response(xml_response, content_type='application/xml')

        # Default to JSON response
        return jsonify(publication_dict), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@publications_bp.route('/docid', methods=['GET'])
def get_publication_by_docid_prefix():
    """
    Fetches a specific publication by its document DocID along with related tables.

    ---
    tags:
      - Publications
    parameters:
      - in: query
        name: docid
        type: string
        required: true
        description: The unique DocID of the publication to retrieve.
      - in: query
        name: type
        type: string
        required: false
        description: The format of the response, either "json" or "xml". Default is "json".
    responses:
      200:
        description: Publication details
      404:
        description: Publication not found
      500:
        description: Internal server error
    """
    try:
        # Get docid from query parameter
        document_docid = request.args.get('docid')

        if not document_docid:
            return jsonify({'error': 'docid parameter is required'}), 400

        # Retrieve the publication data with all related tables using joinedload
        data = Publications.query \
            .options(
                db.joinedload(Publications.publications_files),
                db.joinedload(Publications.publication_documents),
                db.joinedload(Publications.publication_creators),
                db.joinedload(Publications.publication_organizations),
                db.joinedload(Publications.publication_funders),
                db.joinedload(Publications.publication_projects)
            ) \
            .filter_by(document_docid=document_docid) \
            .first()

        if not data:
            return jsonify({'message': 'No matching records found'}), 404

        # Retired DOCiDs: return the tombstone DTO (200) so the minted handle
        # keeps resolving via the SSR landing page.
        if data.deleted_at is not None:
            return jsonify(_tombstone_dto(data)), 200

        # Create a dictionary for the main publication data
        publication_dict = {}
        desired_fields = ['id', 'document_title', 'document_description', 'document_docid',
                          'resource_type_id', 'user_id', 'avatar', 'owner', 'collection_name',
                          'publication_poster_url', 'doi', 'published', 'handle_url',
                          'citation_count', 'influential_citation_count',
                          'open_access_status', 'open_access_url',
                          'openalex_id', 'openalex_topics',
                          'semantic_scholar_id', 'openaire_id',
                          'abstract_text']

        # Update main publication data with Unix timestamp for `published`
        for field in desired_fields:
            if hasattr(data, field):
                if field == 'published' and getattr(data, field):
                    publication_dict[field] = int(getattr(data, field).timestamp())
                else:
                    publication_dict[field] = getattr(data, field)

        # `published` above is the record's creation time in DOCiD (deprecated
        # key); created_at is the same instant as ISO 8601.
        publication_dict['created_at'] = created_at_of(data)

        # Add related data
        publication_dict['publications_files'] = [
            {
                'id': file.id,
                'title': file.title,
                'description': file.description,
                'publication_type_id': file.publication_type_id,
                'file_name': file.file_name,
                'file_type': file.file_type,
                'file_url': file.file_url,
                'identifier': file.identifier,
                'generated_identifier': file.generated_identifier,
                # This file's own publication date and licence; null when unknown.
                'publication_date': publication_date_of(file),
                'license': license_summary(file.license),
            } for file in data.publications_files
        ]

        _rrid_cache = _build_rrid_cache(
            [getattr(doc, 'rrid', None) for doc in data.publication_documents] +
            [getattr(org, 'rrid', None) for org in data.publication_organizations]
        )

        publication_dict['publication_documents'] = [
            {
                'id': doc.id,
                'title': doc.title,
                'description': doc.description,
                'publication_type': doc.publication_type_id,
                'file_url': doc.file_url,
                'identifier': doc.identifier_type_id,
                'generated_identifier': doc.generated_identifier,
                'rrid': getattr(doc, 'rrid', None),
                **(_rrid_cache.get(doc.rrid) or {} if doc.rrid else {})
            } for doc in data.publication_documents
        ]

        national_id_country_by_creator_id = _national_id_creator_countries(data.publication_creators)
        publication_dict['publication_creators'] = [
            {
                'id': creator.id,
                'family_name': creator.family_name,
                'given_name': creator.given_name,
                'identifier': creator.identifier,
                'role': creator.role_id,
                'identifier_type': getattr(creator, 'identifier_type', None),
                'affiliation': creator.affiliation,
                'country': national_id_country_by_creator_id.get(creator.id),
            } for creator in data.publication_creators
        ]

        publication_dict['publication_organizations'] = [
            {
                'id': org.id,
                'name': org.name,
                'type': org.type,
                'other_name': org.other_name,
                'country': org.country,
                'identifier': org.identifier,
                'identifier_type': org.identifier_type,
                'ringgold_id': getattr(org, 'ringgold_id', None),
                'isni': getattr(org, 'isni', None),
                'rrid': getattr(org, 'rrid', None),
                **(_rrid_cache.get(org.rrid) or {} if org.rrid else {})
            } for org in data.publication_organizations
        ]

        publication_dict['research_resources'] = [
            {
                'id': r.id,
                'rrid': r.rrid,
                'rrid_name': r.rrid_name,
                'rrid_description': r.rrid_description,
                'rrid_resource_type': r.rrid_resource_type,
                'rrid_url': r.rrid_url,
            }
            for r in DocidRrid.get_rrids_for_entity('publication', data.id)
        ]

        publication_dict['publication_funders'] = [
            {
                'id': funder.id,
                'name': funder.name,
                'type': funder.type,
                'funder_type': funder.funder_type_id,
                'other_name': funder.other_name,
                'country': funder.country
            } for funder in data.publication_funders
        ]

        publication_dict['publication_projects'] = [
            {
                'id': project.id,
                'title': project.title,
                'raid_id': project.raid_id,
                'description': project.description,
                'identifier': project.identifier,
                'identifier_type': project.identifier_type
            } for project in data.publication_projects
        ]

        # Normalize /uploads URLs (see module-level _normalize_publication_dict).
        _normalize_publication_dict(publication_dict, pub=data)
        publication_dict['location'] = location_to_dict(data.location)
        _redact_national_ids(publication_dict, pub=data)
        publication_dict['repository_status'] = _repository_status_dto(data)

        # Determine response format
        response_type = request.args.get('type', 'json').lower()

        if response_type == 'xml':
            # Convert the dictionary to XML
            root = ET.Element("publication")
            for key, value in publication_dict.items():
                if isinstance(value, list):
                    list_root = ET.SubElement(root, key)
                    for item in value:
                        item_root = ET.SubElement(list_root, "item")
                        for k, v in item.items():
                            ET.SubElement(item_root, k).text = str(v)
                elif isinstance(value, dict):
                    dict_root = ET.SubElement(root, key)
                    for k, v in value.items():
                        ET.SubElement(dict_root, k).text = '' if v is None else str(v)
                else:
                    ET.SubElement(root, key).text = str(value)

            xml_response = ET.tostring(root, encoding='utf-8')
            return Response(xml_response, content_type='application/xml')

        # Default to JSON response
        return jsonify(publication_dict), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@publications_bp.route('/<path:document_docid>', methods=['GET'])
def get_publication_by_docid_simple(document_docid):
    """
    Fetches a specific publication by its document DocID at the root level.
    Similar to get_publication_by_docid but accessible at example.com/{docid}
    
    This endpoint provides the same functionality as /docid/{docid} but with a cleaner URL structure.

    ---
    tags:
      - Publications
    parameters:
      - in: path
        name: document_docid
        type: string
        required: true
        description: The unique DocID of the publication to retrieve.
      - in: query
        name: type
        type: string
        required: false
        description: The format of the response, either "json" or "xml". Default is "json".
    responses:
      200:
        description: Publication details
      404:
        description: Publication not found
      500:
        description: Internal server error
    """
    try:
        # Validate DocID format to avoid conflicts with other routes
        # A typical DocID might look like: 20.500.14351/834ce32a04333cd91d4b
        docid_pattern = r'^\d+(\.\d+)+\/.+$'
        if not re.match(docid_pattern, document_docid):
            # If it doesn't match DocID pattern, return 404 to let other routes handle it
            abort(404)
            
        logger.info(f"get_publication_by_docid_simple called with document_docid={document_docid}")
        
        # Retrieve the publication data with all related tables using joinedload
        data = Publications.query \
            .options(
                db.joinedload(Publications.publications_files),
                db.joinedload(Publications.publication_documents),
                db.joinedload(Publications.publication_creators),
                db.joinedload(Publications.publication_organizations),
                db.joinedload(Publications.publication_funders),
                db.joinedload(Publications.publication_projects)
            ) \
            .filter_by(document_docid=document_docid) \
            .first()

        if not data:
            logger.warning(f"No publication found with DocID: {document_docid}")
            return jsonify({'message': 'No matching records found'}), 404

        # Retired DOCiDs: return the tombstone DTO (200) so the minted handle
        # keeps resolving.
        if data.deleted_at is not None:
            return jsonify(_tombstone_dto(data)), 200

        # Create a dictionary for the main publication data
        publication_dict = {}
        desired_fields = ['id', 'document_title', 'document_description', 'document_docid',
                          'resource_type_id', 'user_id', 'avatar', 'owner', 'collection_name',
                          'publication_poster_url', 'doi', 'published', 'handle_url',
                          'citation_count', 'influential_citation_count',
                          'open_access_status', 'open_access_url',
                          'openalex_id', 'openalex_topics',
                          'semantic_scholar_id', 'openaire_id',
                          'abstract_text']

        # Update main publication data with Unix timestamp for `published`
        for field in desired_fields:
            if hasattr(data, field):
                if field == 'published' and getattr(data, field):
                    publication_dict[field] = int(getattr(data, field).timestamp())
                else:
                    publication_dict[field] = getattr(data, field)

        # `published` above is the record's creation time in DOCiD (deprecated
        # key); created_at is the same instant as ISO 8601.
        publication_dict['created_at'] = created_at_of(data)

        # Add related data
        publication_dict['publications_files'] = [
            {
                'id': file.id,
                'title': file.title,
                'description': file.description,
                'publication_type_id': file.publication_type_id,
                'file_name': file.file_name,
                'file_type': file.file_type,
                'file_url': file.file_url,
                'identifier': file.identifier,
                'generated_identifier': file.generated_identifier,
                # This file's own publication date and licence; null when unknown.
                'publication_date': publication_date_of(file),
                'license': license_summary(file.license),
            } for file in data.publications_files
        ]

        _rrid_cache = _build_rrid_cache(
            [getattr(doc, 'rrid', None) for doc in data.publication_documents] +
            [getattr(org, 'rrid', None) for org in data.publication_organizations]
        )

        publication_dict['publication_documents'] = [
            {
                'id': doc.id,
                'title': doc.title,
                'description': doc.description,
                'publication_type': doc.publication_type_id,
                'file_url': doc.file_url,
                'identifier': doc.identifier_type_id,
                'generated_identifier': doc.generated_identifier,
                'rrid': getattr(doc, 'rrid', None),
                **(_rrid_cache.get(doc.rrid) or {} if doc.rrid else {})
            } for doc in data.publication_documents
        ]

        national_id_country_by_creator_id = _national_id_creator_countries(data.publication_creators)
        publication_dict['publication_creators'] = [
            {
                'id': creator.id,
                'family_name': creator.family_name,
                'given_name': creator.given_name,
                'identifier': creator.identifier,
                'role': creator.role_id,
                'identifier_type': getattr(creator, 'identifier_type', None),
                'affiliation': creator.affiliation,
                'country': national_id_country_by_creator_id.get(creator.id),
            } for creator in data.publication_creators
        ]

        publication_dict['publication_organizations'] = [
            {
                'id': org.id,
                'name': org.name,
                'type': org.type,
                'other_name': org.other_name,
                'country': org.country,
                'identifier': org.identifier,
                'identifier_type': org.identifier_type,
                'ringgold_id': getattr(org, 'ringgold_id', None),
                'isni': getattr(org, 'isni', None),
                'rrid': getattr(org, 'rrid', None),
                **(_rrid_cache.get(org.rrid) or {} if org.rrid else {})
            } for org in data.publication_organizations
        ]

        publication_dict['research_resources'] = [
            {
                'id': r.id,
                'rrid': r.rrid,
                'rrid_name': r.rrid_name,
                'rrid_description': r.rrid_description,
                'rrid_resource_type': r.rrid_resource_type,
                'rrid_url': r.rrid_url,
            }
            for r in DocidRrid.get_rrids_for_entity('publication', data.id)
        ]

        publication_dict['publication_funders'] = [
            {
                'id': funder.id,
                'name': funder.name,
                'type': funder.type,
                'funder_type': funder.funder_type_id,
                'other_name': funder.other_name,
                'country': funder.country
            } for funder in data.publication_funders
        ]

        publication_dict['publication_projects'] = [
            {
                'id': project.id,
                'title': project.title,
                'raid_id': project.raid_id,
                'description': project.description,
                'identifier': project.identifier,
                'identifier_type': project.identifier_type
            } for project in data.publication_projects
        ]

        # Normalize /uploads URLs (see module-level _normalize_publication_dict).
        _normalize_publication_dict(publication_dict, pub=data)
        publication_dict['location'] = location_to_dict(data.location)
        _redact_national_ids(publication_dict, pub=data)
        publication_dict['repository_status'] = _repository_status_dto(data)

        # Determine response format
        response_type = request.args.get('type', 'json').lower()

        if response_type == 'xml':
            # Convert the dictionary to XML
            root = ET.Element("publication")
            for key, value in publication_dict.items():
                if isinstance(value, list):
                    list_root = ET.SubElement(root, key)
                    for item in value:
                        item_root = ET.SubElement(list_root, "item")
                        for k, v in item.items():
                            ET.SubElement(item_root, k).text = str(v)
                elif isinstance(value, dict):
                    dict_root = ET.SubElement(root, key)
                    for k, v in value.items():
                        ET.SubElement(dict_root, k).text = '' if v is None else str(v)
                else:
                    ET.SubElement(root, key).text = str(value)

            xml_response = ET.tostring(root, encoding='utf-8')
            return Response(xml_response, content_type='application/xml')

        # Default to JSON response
        logger.info(f"Successfully retrieved publication for DocID: {document_docid}")
        return jsonify(publication_dict), 200

    except Exception as e:
        logger.error(f"Error retrieving publication by DocID {document_docid}: {str(e)}")
        return jsonify({'error': str(e)}), 500

@publications_bp.route('/publish', methods=['POST'])
@jwt_required()
def create_publication():
    """
    Create a new  Publication

    This endpoint allows users to create a new  publication, including associated files, documents, creators, organizations, funders, and projects.

    ---
    tags:
      -  Publications
    consumes:
      - multipart/form-data
    parameters:
      - name: documentDocid
        in: formData
        type: string
        required: true
        description: The document's unique identifier.
      - name: documentTitle
        in: formData
        type: string
        required: true
        description: The title of the document.
      - name: documentDescription
        in: formData
        type: string
        required: true
        description: A brief description of the document.
      - name: resourceType
        in: formData
        type: string
        required: true
        description: The type of the resource being published.
      - name: user_id
        in: formData
        type: integer
        required: true
        description: The ID of the user creating the publication.
      - name: owner
        in: formData
        type: string
        required: true
        description: The owner of the publication.
      - name: doi
        in: formData
        type: string
        required: true
        description: The DOI of the publication.
      - name: publicationPoster
        in: formData
        type: file
        required: false
        description: The poster image for the publication.
      - name: avatar
        in: formData
        type: string
        required: false
        description: URL to the avatar image of the owner.
      - name: filesPublications[i][publication_date]
        in: formData
        type: string
        required: false
        description: >
          That publication file's own publication date: YYYY, YYYY-MM or
          YYYY-MM-DD, not in the future. Leave it out when unknown.
      - name: filesPublications[i][license_id]
        in: formData
        type: string
        required: false
        description: >
          That publication file's licence: an `id` or `code` from
          /get-list-licenses. Optional; leave it out to publish the file without one.
      - name: rightsDeclaration
        in: formData
        type: string
        required: false
        description: >
          Must be "true" when any publication file has a licence: the depositor
          confirms the rights declaration from /get-list-licenses. Recorded in the
          audit trail.
      - name: location[facility_type]
        in: formData
        type: string
        required: false
        description: >
          Where the physical facility is. Required (with coordinates or a
          physical address) when resourceType is "Physical Facility", optional
          otherwise. A code from /get-list-facility-types. Other location[...]
          fields: source_facility_type, latitude and longitude (WGS84 decimal
          degrees, given together), physical_address (one free-text line),
          geonames_id (a GeoNames id or geonames.org link, from
          /api/v1/geonames/search), geonames_scope (facility, complex or
          locality; required with geonames_id), web_address (http/https),
          public_access (true/false).
          /version takes the same fields; on /update-publication a location
          block replaces the stored one and an all-blank block removes it.
    responses:
      200:
        description:  Publication created successfully.
        schema:
          type: object
          properties:
            message:
              type: string
              description: Success message.
            publication_id:
              type: integer
              description: ID of the created publication.
      400:
        description: Bad Request. Required fields are missing or contain invalid data.
        schema:
          type: object
          properties:
            message:
              type: string
              description: Error message.
      500:
        description: Internal Server Error.
        schema:
          type: object
          properties:
            error:
              type: string
              description: Error message.
    """
    try:
        # Log the start of the request
        logger.info(f"=== START: Create Publication Request at {datetime.now()} ===")
        logger.info(f"Request method: {request.method}")
        logger.info(f"Request URL: {request.url}")
        logger.info(f"Request headers: {dict(request.headers)}")
        
        # Create a complete data dump for logging
        logger.info("=" * 80)
        logger.info("COMPLETE REQUEST DATA DUMP:")
        logger.info("=" * 80)
        
        # Log all form data with INFO level for better visibility
        logger.info("FORM DATA RECEIVED:")
        logger.info("-" * 40)
        for key, value in request.form.items():
            # Truncate very long values for readability
            display_value = value[:500] + "..." if len(value) > 500 else value
            logger.info(f"  {key}: {display_value}")
        logger.info(f"Total form fields: {len(request.form)}")
        
        # Log all files with INFO level
        logger.info("-" * 40)
        logger.info("FILES RECEIVED:")
        logger.info("-" * 40)
        for key, file in request.files.items():
            logger.info(f"  {key}:")
            logger.info(f"    - Filename: {file.filename}")
            logger.info(f"    - Content Type: {file.content_type}")
            logger.info(f"    - Content Length: {file.content_length if hasattr(file, 'content_length') else 'N/A'}")
        logger.info(f"Total files: {len(request.files)}")
        
        # Log request size information
        logger.info("-" * 40)
        logger.info("REQUEST SIZE INFORMATION:")
        logger.info(f"  Content-Length header: {request.headers.get('Content-Length', 'Not specified')}")
        logger.info(f"  Content-Type: {request.headers.get('Content-Type', 'Not specified')}")
        
        logger.info("=" * 80)
        
        # Access form data from request.form and files from request.files
        document_docid = request.form.get('documentDocid')
        document_title = request.form.get('documentTitle')
        document_description = sanitize_rich_text(request.form.get('documentDescription'))
        resource_type = request.form.get('resourceType')
        # Identity comes from the JWT, not the payload. Any submitted `user_id`
        # field is intentionally ignored (would otherwise allow spoofing).
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify({'message': 'Authentication required'}), 401
        user = db.session.get(UserAccount, user_id)
        if not user:
            return jsonify({'message': 'Authenticated user not found'}), 401
        doi = coerce_real_doi(clean_undefined_string(request.form.get('doi')))
        owner = user.full_name or user.email
        publication_poster = request.files.get('publicationPoster')
        avatar = clean_undefined_string(request.form.get('avatar'))  # Assuming it's a URL

        # Log main publication data
        logger.info("Main publication data:")
        logger.info(f"  documentDocid: {document_docid}")
        logger.info(f"  documentTitle: {document_title}")
        logger.info(f"  documentDescription: {document_description[:100]}..." if document_description and len(document_description) > 100 else f"  documentDescription: {document_description}")
        logger.info(f"  resourceType: {resource_type}")
        logger.info(f"  user_id (from JWT): {user_id}")
        logger.info(f"  doi: {doi}")
        logger.info(f"  owner: {owner}")
        logger.info(f"  publicationPoster: {publication_poster.filename if publication_poster else 'None'}")
        logger.info(f"  avatar: {avatar}")

         # Validate required fields
        missing_fields = []

        if not document_docid:
            missing_fields.append('documentDocid')
        if not document_title:
            missing_fields.append('documentTitle')
        if not document_description:
            missing_fields.append('documentDescription')
        if not resource_type:
            missing_fields.append('resourceType')
        # user_id no longer required from payload — derived from JWT above.
        if not owner:
            missing_fields.append('owner')

        if missing_fields:
            logger.warning(f"Missing required fields: {', '.join(missing_fields)}")
            return jsonify({'message': f'Missing required fields: {", ".join(missing_fields)}'}), 400

        # Each publication file's date (optional) and licence (required), plus the
        # rights declaration, are checked before anything is created.
        file_values, file_error = _read_file_dates_and_licenses()
        if file_error:
            return file_error

        # Try to convert the resource_type to an integer
        try:
            resource_type = int(resource_type)
        except ValueError:
            logger.error(f"Invalid resource type '{resource_type}' - not an integer")
            return jsonify({"message": f"Invalid resource type '{resource_type}'."}), 400

        # Now validate the resource type by querying the database
        resource_type_obj = ResourceTypes.query.filter_by(id=resource_type).first()
        if not resource_type_obj:
            logger.error(f"Resource type '{resource_type}' validation failed")
            return jsonify({"message": f"Invalid resource type '{resource_type}'."}), 400

        resource_type_id = resource_type_obj.id
        logger.info(f"Resource type validated: ID={resource_type_id}")

        # Enforce the account-category allowlist: a restricted account may only
        # mint the resource types mapped to its category.
        if not is_resource_type_allowed(user, resource_type_id):
            logger.warning(f"User {user_id} not permitted to mint resource type {resource_type_id}")
            return jsonify({"message": "Resource type not permitted for your account"}), 403

        location_values, location_error = _read_new_location(resource_type_obj)
        if location_error:
            return location_error

        logger.info(f"User validated: ID={user_id}")

        # Handle file uploads if they exist
        publication_poster_url = None
        if publication_poster:
            poster_filename = publication_poster.filename
            publication_poster.save(f'uploads/{poster_filename}')
            # Store as a relative path so the URL keeps working if the public domain
            # ever changes. The read path in get-publications resolves it to an absolute
            # URL via APPLICATION_BASE_URL at response time.
            publication_poster_url = f'/uploads/{poster_filename}'
            logger.info(f"Publication poster saved: {publication_poster_url}")

        # Create the publication record
        publication = Publications(
            user_id=user_id,
            # document_docid=document_docid_live,
            document_docid=document_docid,
            document_title=document_title,
            document_description=document_description,
            owner=owner,
            doi=doi,
            resource_type_id=resource_type_id,
            avatar=avatar,
            publication_poster_url=publication_poster_url
        )
        if location_values:
            publication.location = PublicationLocation(**location_values)
        db.session.add(publication)

        # Flush to get the newly created ID
        db.session.flush()
        publication_id = publication.id
        logger.info(f"Publication created with ID: {publication_id}")
        
        # Schedule CORDRA push to run after 1 minute
        try:
            from app.tasks import push_to_cordra_async
            # Schedule the task to run after 60 seconds
            push_to_cordra_async.apply_async(args=[publication_id], countdown=60)
            logger.info(f"Scheduled CORDRA push for publication {publication_id} to run in 60 seconds")
        except ImportError:
            logger.warning("Celery not configured. CORDRA push will need to be run manually via push_to_cordra.py script")

        # Save PublicationFiles records
        logger.info("Processing PublicationFiles...")
        files_publications = []
        index = 0
        while True:
            file_title = request.form.get(f'filesPublications[{index}][title]')
            if file_title is None:
                break

            file_description = sanitize_rich_text(clean_undefined_string(request.form.get(f'filesPublications[{index}][description]')))
            publication_type = request.form.get(f'filesPublications[{index}][publication_type]')
            file_type = request.form.get(f'filesPublications[{index}][file_type]')
            identifier = request.form.get(f'filesPublications[{index}][identifier]')
            generated_identifier = request.form.get(f'filesPublications[{index}][generated_identifier]')
            file = request.files.get(f'filesPublications_{index}_file')

            logger.info(f"PublicationFile [{index}]:")
            logger.info(f"  title: {file_title}")
            logger.info(f"  description: {file_description}")
            logger.info(f"  publication_type: {publication_type}")
            logger.info(f"  file_type: {file_type}")
            logger.info(f"  identifier: {identifier}")
            logger.info(f"  generated_identifier: {generated_identifier}")
            logger.info(f"  file: {file.filename if file else 'None'}")

            try:
                publication_type = int(publication_type) if publication_type else None
            except ValueError:
                logger.error(f"Invalid publication_type at index {index}: {publication_type}")
                return jsonify({'message': f'Invalid input for publication_type at index {index}. Expected an integer.'}), 400

            # Validate publication type
            if publication_type is None:
                logger.error(f"Publication type is required at index {index}")
                return jsonify({'message': f'Publication type is required at index {index}.'}), 400
                
            publication_type_obj = PublicationTypes.query.filter_by(id=publication_type).first()
            if not publication_type_obj:
                logger.error(f"Invalid publication type '{publication_type}' at index {index}")
                return jsonify({'message': f'Invalid publication type \'{publication_type}\' at index {index}.'}), 400
              
            publication_type_id = publication_type_obj.id
              
            video_url = request.form.get(f'filesPublications[{index}][video_url]', '').strip()
            file_url = None
            file_filename = None
            handle_id = None
            external_id = None
            external_id_type = None

            if file:
                file_filename, saved_path, file_url = _save_upload_collision_safe(file)
                logger.info(f"File saved: {file_url}")

                checksum_fields = checksum_fields_for_upload(saved_path, file_url)

                # Process the identifier
                handle_id, external_id, external_id_type = IdentifierService.process_identifier(generated_identifier)

                files_publications.append(PublicationFiles(
                    publication_id=publication_id,
                    title=file_title,
                    description=file_description,
                    publication_type_id=publication_type_id,
                    file_name=file_filename,
                    file_type=file_type,
                    file_url=file_url,
                    identifier=identifier, # type: ignore
                    generated_identifier=generated_identifier,
                    handle_identifier=handle_id,
                    external_identifier=external_id,
                    external_identifier_type=external_id_type,
                    **_file_columns(file_values[index]),
                    **checksum_fields
                ))

                # CORDRA push has been moved to separate script push_to_cordra.py
                if handle_id:
                    logger.info(f"PublicationFile [{index}] has handle: {handle_id}. CORDRA push will be handled by push_to_cordra.py script")
                else:
                    logger.warning(f"No Handle available for PublicationFile [{index}]")
            elif video_url:
                logger.info(f"PublicationFile [{index}] is an external video link: {video_url}")
                files_publications.append(PublicationFiles(
                    publication_id=publication_id,
                    title=file_title,
                    description=file_description,
                    publication_type_id=publication_type_id,
                    file_name='external_video',
                    file_type='video/external',
                    file_url=video_url,
                    identifier=identifier or '', # type: ignore
                    generated_identifier=generated_identifier or '',
                    handle_identifier=None,
                    external_identifier=None,
                    external_identifier_type=None,
                    **_file_columns(file_values[index]),
                    **external_checksum_fields()
                ))
            else:
                logger.warning(f"PublicationFile [{index}] has no file or video URL - skipping file record creation")
            
            index += 1
        
        if files_publications:
            db.session.bulk_save_objects(files_publications)
            logger.info(f"Saved {len(files_publications)} PublicationFiles")

        # Save PublicationDocuments records
        logger.info("Processing PublicationDocuments...")
        files_documents = []
        index = 0
        while True:
          file_title = request.form.get(f'filesDocuments[{index}][title]')
          if file_title is None:
              break
          
          file_description = sanitize_rich_text(clean_undefined_string(request.form.get(f'filesDocuments[{index}][description]')))
          publication_type = request.form.get(f'filesDocuments[{index}][publication_type]')
          identifier_type_id = request.form.get(f'filesDocuments[{index}][identifier]')
          generated_identifier = request.form.get(f'filesDocuments[{index}][generated_identifier]')
          rrid_value = (request.form.get(f'filesDocuments[{index}][rrid]') or '').strip() or None
          file = request.files.get(f'filesDocuments_{index}_file')
          
          logger.info(f"PublicationDocument [{index}]:")
          logger.info(f"  title: {file_title}")
          logger.info(f"  description: {file_description}")
          logger.info(f"  publication_type: {publication_type}")
          logger.info(f"  identifier_type_id: {identifier_type_id}")
          logger.info(f"  generated_identifier: {generated_identifier}")
          logger.info(f"  rrid: {rrid_value}")
          logger.info(f"  file: {file.filename if file else 'None'}")

          try:
              publication_type = int(publication_type) if publication_type else None
          except ValueError:
              logger.error(f"Invalid publication_type at index {index}: {publication_type}")
              return jsonify({'message': f'Invalid input for Publication Documents publication_type at index {index}. Expected an integer.'}), 400
          
          # Validate publication type
          if publication_type is None:
              logger.error(f"Publication type is required at index {index}")
              return jsonify({'message': f'Publication type is required at index {index}.'}), 400
                
          publication_type_obj = PublicationTypes.query.filter_by(id=publication_type).first()
          if not publication_type_obj:
              logger.error(f"Invalid publication type '{publication_type}' at index {index}")
              return jsonify({'message': f'Invalid publication type \'{publication_type}\' at index {index}.'}), 400
          
          publication_type_id = publication_type_obj.id
          
          # Handle identifier_type_id - make it optional
          validated_identifier_type_id = None
          if identifier_type_id:  # Only process if identifier_type_id is provided
              try:
                  identifier_type_id = int(identifier_type_id)
              except ValueError:
                  logger.error(f"Invalid identifier_type_id at index {index}: {identifier_type_id}")
                  return jsonify({'message': f'Invalid input for identifier_type_id at index {index}. Expected an integer.'}), 400
              
              # Validate identifier type
              identifier_type = PublicationIdentifierTypes.query.filter_by(id=identifier_type_id).first()
              if not identifier_type:
                  logger.error(f"Invalid identifier type ID {identifier_type_id} at index {index}")
                  return jsonify({'message': f'Invalid identifier type ID {identifier_type_id} at index {index}.'}), 400
              
              # If identifier_type_id is provided, generated_identifier is required
              if not generated_identifier or generated_identifier.strip() == '':
                  logger.error(f"Missing generated_identifier when identifier_type_id is provided at index {index}")
                  return jsonify({'message': f'generated_identifier is required when identifier_type_id is provided at index {index}.'}), 400
              
              validated_identifier_type_id = identifier_type_id
          else:
              # If no identifier_type_id, set generated_identifier to None
              generated_identifier = None
          
          file_url = None
          handle_id = None
          external_id = None
          external_id_type = None
          video_url = request.form.get(f'filesDocuments[{index}][video_url]', '').strip()

          if file:
              file_filename, saved_path, file_url = _save_upload_collision_safe(file)
              logger.info(f"File saved: {file_url}")

              checksum_fields = checksum_fields_for_upload(saved_path, file_url)

              # Process the identifier only if we have generated_identifier and a file
              if generated_identifier:
                  handle_id, external_id, external_id_type = IdentifierService.process_identifier(generated_identifier)

              files_documents.append(PublicationDocuments(
                  publication_id=publication_id,
                  title=file_title,
                  description=file_description,
                  publication_type_id=publication_type_id,
                  file_url=file_url,
                  identifier_type_id=validated_identifier_type_id,
                  generated_identifier=generated_identifier,
                  handle_identifier=handle_id,
                  external_identifier=external_id,
                  external_identifier_type=external_id_type,
                  rrid=rrid_value,
                  **checksum_fields
              ))

              # CORDRA push has been moved to separate script push_to_cordra.py
              if handle_id:
                  logger.info(f"PublicationDocument [{index}] has handle: {handle_id}. CORDRA push will be handled by push_to_cordra.py script")
              else:
                  logger.warning(f"No Handle available for PublicationDocument [{index}]")
          elif video_url:
              logger.info(f"PublicationDocument [{index}] is an external video link: {video_url}")
              file_url = video_url
              if generated_identifier:
                  handle_id, external_id, external_id_type = IdentifierService.process_identifier(generated_identifier)
              files_documents.append(PublicationDocuments(
                  publication_id=publication_id,
                  title=file_title,
                  description=file_description,
                  publication_type_id=publication_type_id,
                  file_url=file_url,
                  identifier_type_id=validated_identifier_type_id,
                  generated_identifier=generated_identifier,
                  handle_identifier=handle_id,
                  external_identifier=external_id,
                  external_identifier_type=external_id_type,
                  rrid=rrid_value,
                  **external_checksum_fields()
              ))
          else:
              logger.warning(f"PublicationDocument [{index}] has no file uploaded - skipping document record creation")
          
          index += 1

        if files_documents:
            db.session.bulk_save_objects(files_documents)
            logger.info(f"Saved {len(files_documents)} PublicationDocuments")

        # Save PublicationCreators records
        logger.info("Processing PublicationCreators...")
        creators = []
        index = 0
        while True:
            family_name = request.form.get(f'creators[{index}][family_name]')
            if family_name is None:
                break

            given_name = request.form.get(f'creators[{index}][given_name]')
            identifier_type = request.form.get(f'creators[{index}][identifier]')  # This contains 'orcid', 'isni', etc.
            role_id = request.form.get(f'creators[{index}][role]')
            affiliation = request.form.get(f'creators[{index}][affiliation]') or None
            
            # Get the actual identifier value based on the type
            identifier_value = None
            if identifier_type:
                # Try to get the specific identifier value (e.g., creators[0][orcid] or creators[0][orcid_id])
                identifier_value = request.form.get(f'creators[{index}][{identifier_type}]')
                if not identifier_value:
                    # Try with _id suffix (e.g., creators[0][orcid_id])
                    identifier_value = request.form.get(f'creators[{index}][{identifier_type}_id]')
            
            # Format identifier as resolvable URL
            resolvable_identifier = None
            if identifier_type and identifier_value:
                if identifier_type.lower() == 'orcid':
                    # Format ORCID as resolvable URL - check if already formatted
                    if identifier_value.startswith('https://orcid.org/'):
                        resolvable_identifier = identifier_value
                    elif identifier_value.startswith('orcid.org/'):
                        resolvable_identifier = f"https://{identifier_value}"
                    else:
                        # Just the ORCID ID part, add the full URL
                        resolvable_identifier = f"https://orcid.org/{identifier_value}"
                elif identifier_type.lower() == 'isni':
                    # Format ISNI as resolvable URL
                    if identifier_value.startswith('https://isni.org/'):
                        resolvable_identifier = identifier_value
                    else:
                        resolvable_identifier = f"https://isni.org/isni/{identifier_value}"
                elif identifier_type.lower() == 'viaf':
                    # Format VIAF as resolvable URL
                    if identifier_value.startswith('https://viaf.org/'):
                        resolvable_identifier = identifier_value
                    else:
                        resolvable_identifier = f"https://viaf.org/viaf/{identifier_value}"
                else:
                    # For unknown types, store the raw value
                    resolvable_identifier = identifier_value
            
            logger.info(f"PublicationCreator [{index}]:")
            logger.info(f"  family_name: {family_name}")
            logger.info(f"  given_name: {given_name}")
            logger.info(f"  identifier_type: {identifier_type}")
            logger.info(f"  identifier_value: {identifier_value}")
            logger.info(f"  resolvable_identifier: {resolvable_identifier}")
            logger.info(f"  role_id: {role_id}")
            
            # Debug logging for identifier lookup
            if identifier_type:
                debug_value1 = request.form.get(f'creators[{index}][{identifier_type}]')
                debug_value2 = request.form.get(f'creators[{index}][{identifier_type}_id]')
                logger.info(f"  DEBUG - Looking for creators[{index}][{identifier_type}]: {debug_value1}")
                logger.info(f"  DEBUG - Looking for creators[{index}][{identifier_type}_id]: {debug_value2}")
         
            # try:
            #     role_id = int(role_id) if role_id else None
            # except ValueError:
            #     return jsonify({'message': f'Invalid input for Publication Creators role_id at index {index}. Expected an integer.'}), 400

            # Validate role
            creators_role = CreatorsRoles.validate_creators_role(role_id)
            if not creators_role:
                logger.error(f"Invalid creators role '{role_id}' at index {index}")
                raise ValueError(f"Invalid creators role '{role_id}'.")
            
            role_id  = creators_role.role_id
              
            creators.append(PublicationCreators(
                publication_id=publication_id,
                family_name=family_name,
                given_name=given_name,
                identifier=resolvable_identifier,  # Store the full resolvable URL
                identifier_type=identifier_type,   # Store the type (e.g., 'orcid')
                role_id=role_id,
                affiliation=affiliation
            ))
            index += 1
        
        if creators:
            db.session.bulk_save_objects(creators)
            logger.info(f"Saved {len(creators)} PublicationCreators")

        # Save National ID Creators
        logger.info("Processing National ID Creators...")
        national_id_creators = []
        national_id_creators_index = 0
        while True:
            creator_name = request.form.get(f'creatorsNationalId[{national_id_creators_index}][name]')
            if creator_name is None:
                break

            national_id_number = request.form.get(f'creatorsNationalId[{national_id_creators_index}][national_id_number]', '').strip()
            creator_country = request.form.get(f'creatorsNationalId[{national_id_creators_index}][country]', '').strip()
            creator_name = creator_name.strip()

            logger.info(f"NationalIdCreator [{national_id_creators_index}]: name={creator_name}, national_id={national_id_number}, country={creator_country}")

            if creator_name and national_id_number and creator_country:
                # Upsert into NationalIdResearcher registry
                existing_researcher = NationalIdResearcher.query.filter_by(
                    national_id_number=national_id_number,
                    country=creator_country
                ).first()

                if not existing_researcher:
                    new_researcher = NationalIdResearcher(
                        name=creator_name,
                        national_id_number=national_id_number,
                        country=creator_country
                    )
                    db.session.add(new_researcher)
                    db.session.flush()
                    logger.info(f"Registered new National ID researcher: {creator_name}")
                elif existing_researcher.name != creator_name:
                    existing_researcher.name = creator_name

                # Save as PublicationCreators with identifier_type='national_id'
                national_id_creators.append(PublicationCreators(
                    publication_id=publication_id,
                    family_name=creator_name,
                    given_name='',
                    identifier=national_id_number,
                    identifier_type='national_id',
                    role_id='creator'
                ))

            national_id_creators_index += 1

        if national_id_creators:
            db.session.bulk_save_objects(national_id_creators)
            logger.info(f"Saved {len(national_id_creators)} National ID PublicationCreators")

        # Save PublicationOrganization records
        logger.info("Processing PublicationOrganizations...")
        organizations = []

        # Helper function to format identifier as resolvable URL
        def format_organization_identifier(identifier_type, identifier_value):
            if not identifier_type or not identifier_value:
                return None
            if identifier_type.lower() == 'ror':
                if identifier_value.startswith('https://ror.org/'):
                    return identifier_value
                elif identifier_value.startswith('ror.org/'):
                    return f"https://{identifier_value}"
                else:
                    return f"https://ror.org/{identifier_value}"
            elif identifier_type.lower() == 'grid':
                if not identifier_value.startswith('http'):
                    return f"https://www.grid.ac/institutes/{identifier_value}"
                else:
                    return identifier_value
            elif identifier_type.lower() == 'isni':
                if identifier_value.startswith('https://isni.org/'):
                    return identifier_value
                else:
                    return f"https://isni.org/isni/{identifier_value}"
            elif identifier_type.lower() == 'ringgold':
                if identifier_value.startswith('https://'):
                    return identifier_value
                else:
                    return f"https://www.ringgold.com/ringgold-identifier/?id={identifier_value}"
            else:
                return identifier_value

        # Process organizations from multiple sources: organization[], organizationRor[], organizationIsni[], organizationRinggold[]
        organization_sources = [
            ('organization', None),      # Legacy format with auto-detect identifier type
            ('organizationRor', 'ror'),  # ROR organizations
            ('organizationIsni', 'isni'), # ISNI organizations
            ('organizationRinggold', 'ringgold')  # Ringgold organizations
        ]

        for source_prefix, default_identifier_type in organization_sources:
            index = 0
            while True:
                name = request.form.get(f'{source_prefix}[{index}][name]')
                if name is None:
                    break

                org_type = request.form.get(f'{source_prefix}[{index}][type]')
                other_name = clean_undefined_string(request.form.get(f'{source_prefix}[{index}][other_name]'))
                country = request.form.get(f'{source_prefix}[{index}][country]')

                # Get identifier fields
                identifier_type = request.form.get(f'{source_prefix}[{index}][identifier_type]')
                identifier_value = request.form.get(f'{source_prefix}[{index}][identifier]')

                # Read all known cross-reference fields up-front. Each is a separate
                # column on the row, so we keep them all even when only one is the
                # primary `identifier`.
                ror_id_val      = request.form.get(f'{source_prefix}[{index}][ror_id]')
                ringgold_id_val = request.form.get(f'{source_prefix}[{index}][ringgold_id]')
                isni_val        = request.form.get(f'{source_prefix}[{index}][isni_id]') \
                                   or request.form.get(f'{source_prefix}[{index}][isni]')

                # If no explicit identifier, fall back to ror_id / ringgold_id / isni
                # (in priority order), so the legacy single-identifier columns stay
                # populated for back-compat with existing display code.
                if not identifier_value:
                    candidate, candidate_type = next(
                        ((v, t) for v, t in [
                            (ror_id_val, 'ror'),
                            (ringgold_id_val, 'ringgold'),
                            (isni_val, 'isni'),
                        ] if v),
                        (None, None),
                    )
                    if candidate:
                        identifier_value = candidate
                        if not identifier_type:
                            identifier_type = default_identifier_type or candidate_type
                
            

                # If still no identifier type but we have a default from the source
                if not identifier_type and default_identifier_type and identifier_value:
                    identifier_type = default_identifier_type

                # Legacy fallback for organization[] format
                if source_prefix == 'organization' and not identifier_type and not identifier_value:
                    ror_id = request.form.get(f'{source_prefix}[{index}][ror]')
                    if not ror_id:
                        ror_id = request.form.get(f'{source_prefix}[{index}][ror_id]')
                    if ror_id:
                        identifier_type = 'ror'
                        identifier_value = ror_id
                    else:
                        grid_id = request.form.get(f'{source_prefix}[{index}][grid]')
                        if not grid_id:
                            grid_id = request.form.get(f'{source_prefix}[{index}][grid_id]')
                        if grid_id:
                            identifier_type = 'grid'
                            identifier_value = grid_id

                resolvable_identifier = format_organization_identifier(identifier_type, identifier_value)

                # If the dedicated cross-ref columns weren't filled by their own form fields
                # (legacy frontend sends ISNI under [ror_id], etc.), backfill them from the
                # primary identifier when types match — so the new ringgold_id/isni columns
                # stay lossless regardless of which submit path the frontend used.
                if not isni_val and identifier_type == 'isni' and identifier_value:
                    # Keep 'X' — the final ISNI char is a MOD 11-2 check digit
                    # that can be X, so a digits-only filter would corrupt it.
                    isni_val = ''.join(ch for ch in identifier_value.upper() if ch.isdigit() or ch == 'X')[-16:] or None
                if not ringgold_id_val and identifier_type == 'ringgold' and identifier_value:
                    ringgold_id_val = identifier_value

                rrid_value = (request.form.get(f'{source_prefix}[{index}][rrid]') or '').strip() or None

                logger.info(f"PublicationOrganization [{source_prefix}][{index}]:")
                logger.info(f"  name: {name}")
                logger.info(f"  type: {org_type}")
                logger.info(f"  other_name: {other_name}")
                logger.info(f"  country: {country}")
                logger.info(f"  identifier_type: {identifier_type}")
                logger.info(f"  identifier_value: {identifier_value}")
                logger.info(f"  resolvable_identifier: {resolvable_identifier}")
                logger.info(f"  rrid: {rrid_value}")

                organizations.append(PublicationOrganization(
                    publication_id=publication_id,
                    name=name,
                    type=org_type,
                    other_name=other_name,
                    country=country,
                    identifier=resolvable_identifier,
                    identifier_type=identifier_type,
                    ringgold_id=(ringgold_id_val or None),
                    isni=(isni_val or None),
                    rrid=rrid_value
                ))
                index += 1

        if organizations:
            db.session.bulk_save_objects(organizations)
            logger.info(f"Saved {len(organizations)} PublicationOrganizations")

        # Save PublicationFunders records
        logger.info("Processing PublicationFunders...")
        funders = []
        index = 0
        while True:
            name = request.form.get(f'funders[{index}][name]')
            if name is None:
                break

            other_name = clean_undefined_string(request.form.get(f'funders[{index}][other_name]'))            
            funder_type = request.form.get(f'funders[{index}][type]')
            funder_category = request.form.get(f'funders[{index}][type]')
            country = request.form.get(f'funders[{index}][country]')
            
            # Get identifier fields (e.g., ROR ID)
            identifier_type = request.form.get(f'funders[{index}][identifier_type]')  # e.g., 'ror'
            identifier_value = request.form.get(f'funders[{index}][identifier]')  # e.g., '01ej9dk98'
            
            # If no explicit identifier_type but we have a ROR field, handle it
            if not identifier_type and not identifier_value:
                # Check for specific identifier fields like funders[0][ror] or funders[0][ror_id]
                ror_id = request.form.get(f'funders[{index}][ror]')
                if not ror_id:
                    ror_id = request.form.get(f'funders[{index}][ror_id]')
                if ror_id:
                    identifier_type = 'ror'
                    identifier_value = ror_id
            
            # Format identifier as resolvable URL
            resolvable_identifier = None
            if identifier_type and identifier_value:
                if identifier_type.lower() == 'ror':
                    # Format ROR as resolvable URL
                    # ROR IDs can come with or without the URL prefix
                    if identifier_value.startswith('https://ror.org/'):
                        resolvable_identifier = identifier_value
                    elif identifier_value.startswith('ror.org/'):
                        resolvable_identifier = f"https://{identifier_value}"
                    else:
                        # Just the ID part, add the full URL
                        resolvable_identifier = f"https://ror.org/{identifier_value}"
                elif identifier_type.lower() == 'fundref':
                    # Format FundRef (Crossref Funder ID) as resolvable URL
                    if not identifier_value.startswith('http'):
                        resolvable_identifier = f"https://doi.org/10.13039/{identifier_value}"
                    else:
                        resolvable_identifier = identifier_value
                elif identifier_type.lower() == 'isni':
                    # Format ISNI as resolvable URL
                    resolvable_identifier = f"https://isni.org/isni/{identifier_value}"
                else:
                    # For unknown types, store the raw value
                    resolvable_identifier = identifier_value
            
            logger.info(f"PublicationFunder [{index}]:")
            logger.info(f"  name: {name}")
            logger.info(f"  other_name: {other_name}")
            logger.info(f"  funder_type: {funder_type}")
            logger.info(f"  funder_category: {funder_category}")
            logger.info(f"  country: {country}")
            logger.info(f"  identifier_type: {identifier_type}")
            logger.info(f"  identifier_value: {identifier_value}")
            logger.info(f"  resolvable_identifier: {resolvable_identifier}")
            
            # Debug logging for identifier lookup
            debug_ror1 = request.form.get(f'funders[{index}][ror]')
            debug_ror2 = request.form.get(f'funders[{index}][ror_id]')
            logger.info(f"  DEBUG - Looking for funders[{index}][ror]: {debug_ror1}")
            logger.info(f"  DEBUG - Looking for funders[{index}][ror_id]: {debug_ror2}")
            
            # check funder_type_id
            
            
            try:
                funder_type = int(funder_type) if funder_type else None
            except ValueError:
                logger.error(f"Invalid funder_type at index {index}: {funder_type}")
                return jsonify({'message': f'Invalid input for Publication Funders  funder_type at index {index}. Expected an integer.'}), 400

            # Validate funder type
            if funder_type is None:
                logger.error(f"Funder type is required at index {index}")
                return jsonify({'message': f'Funder type is required at index {index}.'}), 400
                
            funder_type_obj = FunderTypes.query.filter_by(id=funder_type).first()
            if not funder_type_obj:
                logger.error(f"Invalid Funders type '{funder_type}' at index {index}")
                return jsonify({'message': f'Invalid Funders type \'{funder_type}\' at index {index}.'}), 400
            
            funder_type_id = funder_type_obj.id

            funders.append(PublicationFunders(
                publication_id=publication_id,
                name=name,
                type=funder_category,
                funder_type_id=funder_type_id,
                other_name=other_name,
                country=country,
                identifier=resolvable_identifier,  # Store the full resolvable URL
                identifier_type=identifier_type    # Store the type (e.g., 'ror')
            ))
            index += 1
        
        if funders:
            db.session.bulk_save_objects(funders)
            logger.info(f"Saved {len(funders)} PublicationFunders")

        # Save PublicationProjects records
        logger.info("Processing PublicationProjects...")
        projects = []
        index = 0
        while True:
            title = request.form.get(f'projects[{index}][title]')
            if title is None:
                break

            raid_id = request.form.get(f'projects[{index}][raid_id]')
            description = sanitize_rich_text(clean_undefined_string(request.form.get(f'projects[{index}][description]')))
            # For NOT NULL columns, use empty string instead of None
            if description is None:
                description = ""
            
            # Format RAID as identifier
            resolvable_identifier = None
            identifier_type = None
            if raid_id:
                identifier_type = 'raid'
                resolvable_identifier = build_raid_link(raid_id)

            logger.info(f"PublicationProject [{index}]:")
            logger.info(f"  title: {title}")
            logger.info(f"  raid_id: {raid_id}")
            logger.info(f"  description: {description}")
            logger.info(f"  identifier_type: {identifier_type}")
            logger.info(f"  identifier: {resolvable_identifier}")

            projects.append(PublicationProjects(
                publication_id=publication_id,
                title=title,
                raid_id=raid_id,  # Keep for backward compatibility
                description=description,
                identifier=resolvable_identifier,  # Store the full resolvable URL
                identifier_type=identifier_type    # Store as 'raid'
            ))
            index += 1
        
        if projects:
            db.session.bulk_save_objects(projects)
            logger.info(f"Saved {len(projects)} PublicationProjects")

        # Save DocidRrid records (Research Resources)
        logger.info("Processing Research Resources (RRIDs)...")
        rrid_records = []
        index = 0
        while True:
            rrid_value = request.form.get(f'researchResources[{index}][rrid]')
            if rrid_value is None:
                break

            rrid_name = request.form.get(f'researchResources[{index}][rrid_name]')
            rrid_description = clean_undefined_string(request.form.get(f'researchResources[{index}][rrid_description]'))
            rrid_resource_type = request.form.get(f'researchResources[{index}][rrid_resource_type]')
            rrid_url = request.form.get(f'researchResources[{index}][rrid_url]')
            resolved_json_str = request.form.get(f'researchResources[{index}][resolved_json]')

            resolved_json = None
            if resolved_json_str:
                try:
                    resolved_json = json.loads(resolved_json_str)
                except (json.JSONDecodeError, TypeError):
                    logger.warning(f"Could not parse resolved_json for RRID at index {index}")

            logger.info(f"ResearchResource [{index}]:")
            logger.info(f"  rrid: {rrid_value}")
            logger.info(f"  rrid_name: {rrid_name}")
            logger.info(f"  rrid_resource_type: {rrid_resource_type}")

            rrid_records.append(DocidRrid(
                entity_type='publication',
                entity_id=publication_id,
                rrid=rrid_value,
                rrid_name=rrid_name,
                rrid_description=rrid_description,
                rrid_resource_type=rrid_resource_type,
                rrid_url=rrid_url,
                resolved_json=resolved_json,
                last_resolved_at=datetime.utcnow(),
            ))
            index += 1

        if rrid_records:
            db.session.bulk_save_objects(rrid_records)
            logger.info(f"Saved {len(rrid_records)} DocidRrid records")

        # The depositor's rights declaration, covering every licensed publication
        # file (keyed by the file's 1-based position in the form).
        if _licensed_files(file_values):
            _add_rights_declaration(publication_id, user_id, rights_declaration_record(
                _licensed_files(file_values)))

        # Commit all changes
        db.session.commit()

        logger.info(f"=== SUCCESS: Publication created successfully with ID: {publication_id} ===")

        # Attach Local Contexts projects (optional; only meaningful for IK/Cultural Heritage resource types).
        # Failures here do NOT roll back the publication — they surface in the response so the UI can prompt retry.
        lc_attached, lc_failed = [], []
        lc_projects_raw = request.form.get('local_contexts_projects')
        if lc_projects_raw:
            try:
                from app.routes.localcontexts import attach_lc_project_to_publication
                lc_projects = json.loads(lc_projects_raw)
                if isinstance(lc_projects, list):
                    for entry in lc_projects:
                        ext_id = entry.get('external_id') if isinstance(entry, dict) else None
                        if not ext_id:
                            lc_failed.append({"external_id": None, "error": "missing external_id"})
                            continue
                        try:
                            with db.session.begin_nested():
                                result = attach_lc_project_to_publication(
                                    pub_id=publication_id,
                                    external_id=ext_id,
                                    user_id=user_id,
                                    ip_address=request.remote_addr,
                                )
                        except Exception as inner_e:
                            logger.exception(f"LC attach savepoint failure for {ext_id}")
                            lc_failed.append({"external_id": ext_id, "error": str(inner_e)})
                            continue
                        (lc_attached if result.get('success') else lc_failed).append(result)
                    db.session.commit()
            except Exception as e:
                logger.exception("LC attach phase failed")
                db.session.rollback()
                lc_failed.append({"external_id": None, "error": f"LC attach phase: {e}"})

        # Prepare full publication data to return
        publication_data = {
            'id': publication.id,
            'document_title': publication.document_title,
            'document_description': publication.document_description,
            'document_docid': publication.document_docid,
            'resource_type_id': publication.resource_type_id,
            'user_id': publication.user_id,
            'owner': publication.owner,
            'doi': publication.doi,
            'avatar': publication.avatar,
            'publication_poster_url': publication.publication_poster_url,
            'created_at': created_at_of(publication),
            # Deprecated: record creation time; use created_at.
            'published': int(publication.published.timestamp()) if publication.published else None
        }

        return jsonify({
            "message": "Publication created successfully",
            "publication_id": publication_id,
            "publication": publication_data,
            "local_contexts_attached": lc_attached,
            "local_contexts_failed": lc_failed,
        }), 200

    except Exception as e:
        logger.error(f"=== ERROR: Failed to create publication ===")
        logger.error(f"Error type: {type(e).__name__}")
        logger.error(f"Error message: {str(e)}")
        logger.error(f"Stack trace:", exc_info=True)
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


# ===== DRAFT MANAGEMENT ENDPOINTS =====

@publications_bp.route('/draft', methods=['POST'])
@jwt_required()
@database_user_required
def save_draft():
    """
    Save draft form data for assign-docid form
    ---
    tags:
      - Publications
    consumes:
      - application/json
    parameters:
      - name: body
        in: body
        required: true
        schema:
          type: object
          properties:
            email:
              type: string
              description: User email
            resource_type_id:
              type: integer
              description: Resource type ID for this draft
            formData:
              type: object
              description: Complete form state
    responses:
      200:
        description: Draft saved successfully
      400:
        description: Missing required data
      500:
        description: Internal server error
    """
    try:
        data = request.get_json()

        if not data:
            return jsonify({'error': 'No data provided'}), 400

        email = g.current_user.email
        resource_type_id = data.get('resource_type_id')
        form_data = data.get('formData')

        if not email or not form_data:
            return jsonify({'error': 'Email and formData are required'}), 400

        # Default to resource_type_id=1 if not provided (backward compatibility)
        if not resource_type_id:
            resource_type_id = 1

        # Validate the resource type exists, then enforce the account-category allowlist
        # so a restricted account cannot stage a draft for a disallowed resource type.
        if not ResourceTypes.query.filter_by(id=resource_type_id).first():
            return jsonify({'error': f"Invalid resource type '{resource_type_id}'."}), 400
        if not is_resource_type_allowed(g.current_user, resource_type_id):
            return jsonify({'error': 'Resource type not permitted for your account'}), 403

        logger.info(f"Saving draft for user: {email}, resource_type_id: {resource_type_id}")

        # Save draft data
        draft = PublicationDrafts.save_draft(email, resource_type_id, form_data)

        return jsonify({
            'message': 'Draft saved successfully',
            'timestamp': draft.updated_at.isoformat(),
            'resource_type_id': draft.resource_type_id,
            'saved': True
        }), 200

    except Exception as e:
        # Roll back so a failed save cannot leave the pooled session in a
        # PendingRollbackError state that breaks every subsequent request on
        # this worker.
        db.session.rollback()
        logger.error(f"Error saving draft: {str(e)}")
        return jsonify({'error': 'Failed to save draft'}), 500


@publications_bp.route('/draft/<email>', methods=['GET'])
@jwt_required()
@identity_owner_or_admin_required("email", "email")
def get_all_drafts_for_user(email):
    """
    Get all saved drafts for user (returns array of drafts)
    ---
    tags:
      - Publications
    parameters:
      - name: email
        in: path
        type: string
        required: true
        description: User email
    responses:
      200:
        description: Drafts retrieved successfully
      500:
        description: Internal server error
    """
    try:
        logger.info(f"Retrieving all drafts for user: {email}")

        drafts = PublicationDrafts.get_all_drafts_by_email(email)

        if not drafts:
            return jsonify({
                'message': 'No drafts found',
                'hasDrafts': False,
                'drafts': []
            }), 200

        return jsonify({
            'hasDrafts': True,
            'drafts': [draft.to_dict() for draft in drafts],
            'count': len(drafts),
            'message': 'Drafts retrieved successfully'
        }), 200

    except Exception as e:
        logger.error(f"Error retrieving drafts: {str(e)}")
        return jsonify({'error': 'Failed to retrieve drafts'}), 500


@publications_bp.route('/draft/<email>/<int:resource_type_id>', methods=['GET'])
@jwt_required()
@identity_owner_or_admin_required("email", "email")
def get_specific_draft(email, resource_type_id):
    """
    Get specific draft for user by email and resource_type_id
    ---
    tags:
      - Publications
    parameters:
      - name: email
        in: path
        type: string
        required: true
        description: User email
      - name: resource_type_id
        in: path
        type: integer
        required: true
        description: Resource type ID
    responses:
      200:
        description: Draft data retrieved successfully
      404:
        description: No draft data found
      500:
        description: Internal server error
    """
    try:
        logger.info(f"Retrieving draft for user: {email}, resource_type_id: {resource_type_id}")

        draft = PublicationDrafts.get_draft(email, resource_type_id)

        if not draft:
            return jsonify({'message': 'No draft found', 'hasDraft': False}), 200

        return jsonify({
            'hasDraft': True,
            'formData': draft.form_data,
            'resource_type_id': draft.resource_type_id,
            'resource_type_name': draft.resource_type.resource_type if draft.resource_type else None,
            'lastSaved': draft.updated_at.isoformat(),
            'message': 'Draft retrieved successfully'
        }), 200

    except Exception as e:
        logger.error(f"Error retrieving draft: {str(e)}")
        return jsonify({'error': 'Failed to retrieve draft'}), 500


@publications_bp.route('/draft/<email>/<int:resource_type_id>', methods=['DELETE'])
@jwt_required()
@database_user_required
def delete_draft_data(email, resource_type_id):
    """
    Delete specific draft after successful submission
    ---
    tags:
      - Publications
    parameters:
      - name: email
        in: path
        type: string
        required: true
        description: User email
      - name: resource_type_id
        in: path
        type: integer
        required: true
        description: Resource type ID
    responses:
      200:
        description: Draft deleted successfully
      404:
        description: No draft found
      500:
        description: Internal server error
    """
    try:
        if g.current_user.email.lower() != email.lower() and g.current_user.role != 'admin':
            return jsonify({'error': 'Forbidden'}), 403
        logger.info(f"Deleting draft for user: {email}, resource_type_id: {resource_type_id}")

        deleted = PublicationDrafts.delete_draft(email, resource_type_id)

        if deleted:
            return jsonify({'message': 'Draft deleted successfully'}), 200
        else:
            return jsonify({'message': 'No draft found to delete'}), 404

    except Exception as e:
        logger.error(f"Error deleting draft: {str(e)}")
        return jsonify({'error': 'Failed to delete draft'}), 500


@publications_bp.route('/drafts/stats', methods=['GET'])
def get_draft_stats():
    """
    Get draft statistics for admin dashboard (optional)
    ---
    tags:
      - Publications
    responses:
      200:
        description: Draft statistics
      500:
        description: Internal server error
    """
    try:
        total_drafts = PublicationDrafts.get_user_drafts_count()

        return jsonify({
            'totalDrafts': total_drafts,
            'message': 'Draft statistics retrieved successfully'
        }), 200

    except Exception as e:
        logger.error(f"Error retrieving draft stats: {str(e)}")
        return jsonify({'error': 'Failed to retrieve draft statistics'}), 500


@publications_bp.route('/draft/by-user/<int:user_id>', methods=['GET'])
@jwt_required()
@owner_or_admin_required("user_id")
def get_drafts_by_user_id(user_id):
    """
    Get all saved drafts for user by user_id
    ---
    tags:
      - Publications
    parameters:
      - name: user_id
        in: path
        type: integer
        required: true
        description: User ID
    responses:
      200:
        description: Drafts retrieved successfully
      404:
        description: User not found
      500:
        description: Internal server error
    """
    try:
        logger.info(f"Retrieving all drafts for user_id: {user_id}")

        # First, get the user's email from user_id
        user = UserAccount.query.get(user_id)
        if not user:
            return jsonify({
                'error': 'User not found',
                'hasDrafts': False
            }), 404

        # Get all drafts for this user
        drafts = PublicationDrafts.get_all_drafts_by_email(user.email)

        if not drafts:
            return jsonify({
                'message': 'No drafts found',
                'hasDrafts': False,
                'drafts': [],
                'user_email': user.email
            }), 200

        return jsonify({
            'hasDrafts': True,
            'drafts': [draft.to_dict() for draft in drafts],
            'count': len(drafts),
            'user_email': user.email,
            'message': 'Drafts retrieved successfully'
        }), 200

    except Exception as e:
        logger.error(f"Error retrieving draft by user_id: {str(e)}")
        return jsonify({'error': 'Failed to retrieve draft'}), 500


@publications_bp.route('/update-publication/<int:publication_id>', methods=['PUT'])
@jwt_required()
def update_publication(publication_id):
    """
    Update an existing publication
    
    This endpoint allows users to update their own publications, including associated files, documents, 
    creators, organizations, funders, and projects. Changes are logged in the audit trail.
    
    ---
    tags:
      - Publications
    consumes:
      - multipart/form-data
    parameters:
      - name: publication_id
        in: path
        type: integer
        required: true
        description: The unique identifier of the publication to update.
      - name: user_id
        in: formData
        type: integer
        required: true
        description: The ID of the user updating the publication (must own the publication).
      - name: documentTitle
        in: formData
        type: string
        required: false
        description: The updated title of the document.
      - name: documentDescription
        in: formData
        type: string
        required: false
        description: The updated description of the document.
      - name: resourceType
        in: formData
        type: string
        required: false
        description: The updated type of the resource.
      - name: doi
        in: formData
        type: string
        required: false
        description: The updated DOI of the publication.
      - name: publicationPoster
        in: formData
        type: file
        required: false
        description: The updated poster image for the publication.
      - name: avatar
        in: formData
        type: string
        required: false
        description: Updated URL to the avatar image of the owner.
    responses:
      200:
        description: Publication updated successfully.
        schema:
          type: object
          properties:
            message:
              type: string
              description: Success message.
            publication_id:
              type: integer
              description: ID of the updated publication.
      400:
        description: Bad Request. Invalid data or missing required fields.
      403:
        description: Forbidden. User doesn't own this publication.
      404:
        description: Publication not found.
      500:
        description: Internal Server Error.
    """
    try:
        logger.info(f"=== START: Update Publication Request for ID {publication_id} at {datetime.now()} ===")

        # Identity comes from the signed JWT, not from client-supplied form fields.
        from flask_jwt_extended import get_jwt_identity
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify({'message': 'Authentication required'}), 401
        
        # Check if publication exists and user owns it
        publication = Publications.query.filter_by(id=publication_id).first()
        if not publication:
            logger.warning(f"Publication not found with ID: {publication_id}")
            return jsonify({'message': 'Publication not found'}), 404
            
        if publication.user_id != user_id:
            logger.warning(f"Access denied: User {user_id} doesn't own publication {publication_id}")
            return jsonify({'message': 'Access denied: You can only edit your own publications'}), 403
        
        # Check publication status (workflow state validation)
        # Note: Add status field check when available in Publications model
        # For now, assume all publications can be edited
        
        # Get client information for audit trail
        ip_address = request.environ.get('HTTP_X_REAL_IP', request.remote_addr)
        user_agent = request.headers.get('User-Agent', '')
        
        # Track changes for audit trail
        changes_made = []
        
        # Log request data for debugging
        logger.info("Update request form data:")
        for key, value in request.form.items():
            display_value = value[:100] + "..." if len(value) > 100 else value
            logger.info(f"  {key}: {display_value}")
        
        # Update title if provided
        new_title = request.form.get('documentTitle')
        if new_title and new_title != publication.document_title:
            old_value = publication.document_title
            publication.document_title = new_title
            changes_made.append({
                'field': 'document_title',
                'old_value': old_value,
                'new_value': new_title
            })
            logger.info(f"Title updated from '{old_value}' to '{new_title}'")
        
        # Update description if provided  
        new_description = sanitize_rich_text(request.form.get('documentDescription'))
        if new_description and new_description != publication.document_description:
            old_value = publication.document_description
            publication.document_description = new_description
            changes_made.append({
                'field': 'document_description',
                'old_value': old_value,
                'new_value': new_description
            })
            logger.info(f"Description updated")
        
        # Update resource type if provided
        new_resource_type = request.form.get('resourceType')
        if new_resource_type:
            try:
                resource_type_id = int(new_resource_type)
                # Validate resource type exists
                resource_type_obj = ResourceTypes.query.filter_by(id=resource_type_id).first()
                if not resource_type_obj:
                    return jsonify({'message': f'Invalid resource type ID: {resource_type_id}'}), 400

                # Enforce the account-category allowlist on the new resource type.
                if not is_resource_type_allowed(db.session.get(UserAccount, user_id), resource_type_id):
                    logger.warning(f"User {user_id} not permitted to set resource type {resource_type_id}")
                    return jsonify({'message': 'Resource type not permitted for your account'}), 403

                if resource_type_id != publication.resource_type_id:
                    old_value = publication.resource_type_id
                    publication.resource_type_id = resource_type_id
                    changes_made.append({
                        'field': 'resource_type_id',
                        'old_value': str(old_value),
                        'new_value': str(resource_type_id)
                    })
                    logger.info(f"Resource type updated from {old_value} to {resource_type_id}")
            except ValueError:
                return jsonify({'message': f'Invalid resource type format: {new_resource_type}'}), 400

        # Location: a location[...] block replaces the stored one (all blank
        # removes it); no block leaves it as it is. A Physical Facility keeps one.
        location_provided, location_values, location_error = read_location_form(request.form)
        if location_error:
            db.session.rollback()
            return jsonify({'message': location_error}), 400
        keeps_location = location_values is not None if location_provided else publication.location is not None
        if not keeps_location and requires_location(db.session.get(ResourceTypes, publication.resource_type_id)):
            db.session.rollback()
            return jsonify({'message': LOCATION_REQUIRED_MESSAGE}), 400
        if location_provided:
            old_location = location_to_dict(publication.location)
            if location_values is None:
                publication.location = None
            elif publication.location is None:
                publication.location = PublicationLocation(**location_values)
            else:
                for field, value in location_values.items():
                    setattr(publication.location, field, value)
            new_location = location_to_dict(publication.location)
            if new_location != old_location:
                changes_made.append({
                    'field': 'location',
                    'old_value': json.dumps(old_location) if old_location else None,
                    'new_value': json.dumps(new_location) if new_location else None,
                })
                logger.info("Location updated")

        # Update DOI if provided. Only accept real CrossRef/DataCite DOIs;
        # silently drop DOCiD Handles or other malformed inputs.
        new_doi = coerce_real_doi(clean_undefined_string(request.form.get('doi')))
        if new_doi and new_doi != publication.doi:
            old_value = publication.doi
            publication.doi = new_doi
            changes_made.append({
                'field': 'doi',
                'old_value': old_value,
                'new_value': new_doi
            })
            logger.info(f"DOI updated from '{old_value}' to '{new_doi}'")
        
        # Update avatar if provided
        new_avatar = clean_undefined_string(request.form.get('avatar'))
        if new_avatar and new_avatar != publication.avatar:
            old_value = publication.avatar
            publication.avatar = new_avatar
            changes_made.append({
                'field': 'avatar',
                'old_value': old_value,
                'new_value': new_avatar
            })
            logger.info(f"Avatar updated")
        
        # Handle file uploads (publication poster)
        publication_poster = request.files.get('publicationPoster')
        if publication_poster and publication_poster.filename:
            from werkzeug.utils import secure_filename
            from urllib.parse import quote as url_quote
            poster_filename = secure_filename(publication_poster.filename)
            os.makedirs('uploads', exist_ok=True)
            publication_poster.save(f'uploads/{poster_filename}')
            base_url = (os.environ.get('PUBLIC_BASE_URL') or Config.APPLICATION_BASE_URL or '').rstrip('/')
            new_poster_url = f"{base_url}/uploads/{url_quote(poster_filename)}"
            old_poster_url = publication.publication_poster_url
            publication.publication_poster_url = new_poster_url[:255]
            changes_made.append({
                'field': 'publication_poster_url',
                'old_value': old_poster_url,
                'new_value': new_poster_url,
            })
            logger.info(f"Publication poster updated to {new_poster_url}")
        
        # Update the updated_at and updated_by fields
        publication.updated_at = datetime.utcnow()
        publication.updated_by = user_id
        
        # Save changes to database
        if changes_made:
            try:
                db.session.commit()
                logger.info(f"Publication {publication_id} updated successfully with {len(changes_made)} changes")
                
                # Log each change in audit trail
                for change in changes_made:
                    PublicationAuditTrail.log_change(
                        publication_id=publication_id,
                        user_id=user_id,
                        action='UPDATE',
                        field_name=change['field'],
                        old_value=change['old_value'],
                        new_value=change['new_value'],
                        ip_address=ip_address,
                        user_agent=user_agent
                    )
                    logger.info(f"Audit trail logged for field: {change['field']}")
                
                return jsonify({
                    'message': 'Publication updated successfully',
                    'publication_id': publication_id,
                    'changes_count': len(changes_made)
                }), 200
                
            except Exception as e:
                db.session.rollback()
                logger.error(f"Database error during update: {str(e)}")
                return jsonify({'error': 'Failed to save changes to database'}), 500
        else:
            logger.info(f"No changes detected for publication {publication_id}")
            return jsonify({
                'message': 'No changes detected',
                'publication_id': publication_id,
                'changes_count': 0
            }), 200
            
    except Exception as e:
        logger.error(f"Error updating publication {publication_id}: {str(e)}")
        return jsonify({'error': 'Internal server error during publication update'}), 500


# Helper endpoint to get publication for editing (with user ownership validation)
@publications_bp.route('/get-publication-for-edit/<int:publication_id>', methods=['GET'])
@jwt_required()
def get_publication_for_edit(publication_id):
    """
    Get publication data specifically for editing purposes
    
    This endpoint returns publication data with user ownership validation and includes
    all related data needed for the edit form.
    
    ---
    tags:
      - Publications
    parameters:
      - name: publication_id
        in: path
        type: integer
        required: true
        description: The unique identifier of the publication.
      - name: user_id
        in: query
        type: integer
        required: true
        description: The user ID requesting edit access (must own the publication).
    responses:
      200:
        description: Publication data for editing
      400:
        description: Missing or invalid user_id
      403:
        description: Access denied - user doesn't own the publication
      404:
        description: Publication not found
      500:
        description: Internal server error
    """
    try:
        logger.info(f"Get publication for edit: ID={publication_id}")

        # Identity comes from the signed JWT, not from query string.
        from flask_jwt_extended import get_jwt_identity
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify({'message': 'Authentication required'}), 401
        
        # Check if publication exists
        publication = Publications.query.filter_by(id=publication_id).first()
        if not publication:
            logger.warning(f"Publication not found with ID: {publication_id}")
            return jsonify({'message': 'Publication not found'}), 404
        
        # Check user ownership
        if publication.user_id != user_id:
            logger.warning(f"Edit access denied: Publication {publication_id} does not belong to user {user_id}")
            return jsonify({'message': 'Access denied: You can only edit your own publications'}), 403
        
        # Check publication status (workflow state validation)
        # TODO: Implement status checking when status field is available
        # For now, assume all publications can be edited
        
        # Use existing get_publication endpoint logic but with ownership already validated
        # Fetch publication with all related data
        data = Publications.query \
            .options(
                db.joinedload(Publications.publications_files),
                db.joinedload(Publications.publication_documents),
                db.joinedload(Publications.publication_creators),
                db.joinedload(Publications.publication_organizations),
                db.joinedload(Publications.publication_funders),
                db.joinedload(Publications.publication_projects)
            ) \
            .filter_by(id=publication_id) \
            .first()
        
        if data is None:
            logger.error(f"Publication data with ID {publication_id} couldn't be loaded with relations")
            return jsonify({'message': 'Error loading publication data'}), 500
        
        # Build response data (similar to get_publication but optimized for editing)
        publication_dict = {}
        desired_fields = ['id', 'document_title', 'document_description', 'document_docid',
                          'resource_type_id', 'user_id', 'avatar', 'owner', 'publication_poster_url', 
                          'doi', 'published', 'updated_at', 'updated_by']
        
        for field in desired_fields:
            if hasattr(data, field):
                value = getattr(data, field)
                if field in ['published', 'updated_at'] and value:
                    publication_dict[field] = int(value.timestamp())
                else:
                    publication_dict[field] = value
        
        publication_dict['created_at'] = created_at_of(data)

        # Add related data
        publication_dict['publications_files'] = [
            {
                'id': file.id,
                'title': file.title,
                'description': file.description,
                'publication_type_id': file.publication_type_id,
                'file_name': file.file_name,
                'file_type': file.file_type,
                'file_url': file.file_url,
                'identifier': file.identifier,
                'generated_identifier': file.generated_identifier,
                'handle_identifier': getattr(file, 'handle_identifier', None),
                'external_identifier': getattr(file, 'external_identifier', None),
                'external_identifier_type': getattr(file, 'external_identifier_type', None),
                # The edit form pre-fills each file's date and licence from these.
                'publication_date': publication_date_of(file),
                'license': license_summary(file.license),
            } for file in data.publications_files
        ]

        _rrid_cache = _build_rrid_cache(
            [getattr(doc, 'rrid', None) for doc in data.publication_documents] +
            [getattr(org, 'rrid', None) for org in data.publication_organizations]
        )

        publication_dict['publication_documents'] = [
            {
                'id': doc.id,
                'title': doc.title,
                'description': doc.description,
                'publication_type': doc.publication_type_id,
                'file_url': doc.file_url,
                'identifier': doc.identifier_type_id,
                'generated_identifier': doc.generated_identifier,
                'handle_identifier': getattr(doc, 'handle_identifier', None),
                'external_identifier': getattr(doc, 'external_identifier', None),
                'external_identifier_type': getattr(doc, 'external_identifier_type', None),
                'rrid': getattr(doc, 'rrid', None),
                **(_rrid_cache.get(doc.rrid) or {} if doc.rrid else {})
            } for doc in data.publication_documents
        ]
        
        national_id_country_by_creator_id = _national_id_creator_countries(data.publication_creators)

        publication_dict['publication_creators'] = [
            {
                'id': creator.id,
                'family_name': creator.family_name,
                'given_name': creator.given_name,
                'identifier': creator.identifier,
                'role': creator.role_id,
                'identifier_type': getattr(creator, 'identifier_type', None),
                'affiliation': getattr(creator, 'affiliation', None),
                'country': national_id_country_by_creator_id.get(creator.id),
            } for creator in data.publication_creators
        ]
        
        publication_dict['publication_organizations'] = [
            {
                'id': org.id,
                'name': org.name,
                'type': org.type,
                'other_name': org.other_name,
                'country': org.country,
                'identifier': getattr(org, 'identifier', None),
                'identifier_type': getattr(org, 'identifier_type', None),
                'ringgold_id': getattr(org, 'ringgold_id', None),
                'isni': getattr(org, 'isni', None),
                'rrid': getattr(org, 'rrid', None),
                **(_rrid_cache.get(org.rrid) or {} if org.rrid else {})
            } for org in data.publication_organizations
        ]

        publication_dict['research_resources'] = [
            {
                'id': r.id,
                'rrid': r.rrid,
                'rrid_name': r.rrid_name,
                'rrid_description': r.rrid_description,
                'rrid_resource_type': r.rrid_resource_type,
                'rrid_url': r.rrid_url,
            }
            for r in DocidRrid.get_rrids_for_entity('publication', data.id)
        ]

        publication_dict['publication_funders'] = [
            {
                'id': funder.id,
                'name': funder.name,
                'type': funder.type,
                'funder_type_id': funder.funder_type_id,
                'other_name': funder.other_name,
                'country': funder.country,
                'identifier': funder.identifier,
                'identifier_type': funder.identifier_type
            } for funder in data.publication_funders
        ]

        publication_dict['publication_projects'] = [
            {
                'id': project.id,
                'title': project.title,
                'description': project.description,
                'raid_id': project.raid_id,
                'identifier': project.identifier,
                'identifier_type': project.identifier_type
            } for project in data.publication_projects
        ]
        
        _normalize_publication_dict(publication_dict, pub=data)
        publication_dict['location'] = location_to_dict(data.location)

        logger.info(f"Publication data for edit retrieved successfully: ID={publication_id}, User={user_id}")
        return jsonify(publication_dict), 200

    except Exception as e:
        logger.error(f"Error retrieving publication for edit {publication_id}: {str(e)}")
        return jsonify({'error': 'Internal server error'}), 500


def _soft_delete_publication(publication_id):
    """
    Soft-delete (retire) a publication. Keeps the minted DOCiD handle resolving
    by leaving the row in place; the public view renders a tombstone.

    Owner-only. Idempotent: a second call by the owner returns 200 with the
    existing deleted_at and does not double-write.
    """
    current_user_id = get_jwt_identity()
    try:
        current_user_id_int = int(current_user_id)
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid user identity'}), 401

    publication = Publications.query.get(publication_id)
    if not publication:
        logger.warning(f"Publication not found: ID={publication_id}")
        return jsonify({'error': 'Publication not found'}), 404

    # Ownership check FIRST — must not leak existence/timing across users.
    if publication.user_id != current_user_id_int:
        logger.warning(
            f"User {current_user_id_int} attempted to retire publication {publication_id} "
            f"owned by user {publication.user_id}"
        )
        return jsonify({'error': 'You do not have permission to retire this publication'}), 403

    # Idempotent on already-deleted (after auth)
    if publication.deleted_at is not None:
        return jsonify({
            'message': 'Already retired',
            'publication_id': publication_id,
            'deleted_at': publication.deleted_at.isoformat() + 'Z',
        }), 200

    body = request.get_json(silent=True) or {}
    reason = (body.get('reason') or '').strip()[:500] or None

    now = datetime.utcnow()
    publication.deleted_at = now
    publication.deleted_by = current_user_id_int
    publication.deletion_reason = reason
    db.session.add(publication)

    try:
        PublicationAuditTrail.log_change(
            publication_id=publication.id,
            user_id=current_user_id_int,
            action='SOFT_DELETE',
            field_name='deleted_at',
            old_value=None,
            new_value=json.dumps({
                'deleted_at': now.isoformat() + 'Z',
                'reason': reason,
            }),
            ip_address=request.remote_addr,
            user_agent=request.headers.get('User-Agent'),
        )
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error retiring publication {publication_id}: {e}")
        return jsonify({'error': 'Failed to retire publication'}), 500

    logger.info(
        f"Publication retired: ID={publication_id}, DOCiD={publication.document_docid}, "
        f"user={current_user_id_int}, reason={reason!r}"
    )
    return jsonify({
        'message': 'Publication retired successfully',
        'publication_id': publication_id,
        'deleted_at': now.isoformat() + 'Z',
    }), 200


@publications_bp.route('/<int:publication_id>', methods=['DELETE'])
@jwt_required()
def delete_publication(publication_id):
    """
    Retire (soft-delete) a publication by ID. Owner-only.

    Keeps the minted DOCiD handle resolving; the public route renders a
    tombstone instead of the full record. Restore via POST /<id>/restore.
    ---
    tags:
      - Publications
    security:
      - Bearer: []
    parameters:
      - name: publication_id
        in: path
        type: integer
        required: true
    responses:
      200:
        description: Publication retired
      401:
        description: Authentication required
      403:
        description: Not the owner
      404:
        description: Publication not found
    """
    return _soft_delete_publication(publication_id)


@publications_bp.route('/<int:publication_id>/delete', methods=['POST'])
@jwt_required()
def soft_delete_publication_post(publication_id):
    """
    POST variant of retire/soft-delete — preferred for new clients because it
    reliably carries a JSON body ({"reason": "..."}).
    ---
    tags:
      - Publications
    security:
      - Bearer: []
    """
    return _soft_delete_publication(publication_id)


@publications_bp.route('/<int:publication_id>/restore', methods=['POST'])
@jwt_required()
def restore_publication(publication_id):
    """
    Restore a previously retired publication. Owner-only. Idempotent: a call
    against an already-active record returns 200 without writes.
    ---
    tags:
      - Publications
    security:
      - Bearer: []
    """
    current_user_id = get_jwt_identity()
    try:
        current_user_id_int = int(current_user_id)
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid user identity'}), 401

    publication = Publications.query.get(publication_id)
    if not publication:
        return jsonify({'error': 'Publication not found'}), 404

    if publication.user_id != current_user_id_int:
        return jsonify({'error': 'You do not have permission to restore this publication'}), 403

    if publication.deleted_at is None:
        return jsonify({
            'message': 'Already active',
            'publication_id': publication_id,
        }), 200

    # The holding repository hides this record; restoring it on DOCiD would
    # publish metadata the institution has restricted. It is lifted
    # automatically when the record is public in DSpace again.
    mapping = getattr(publication, 'dspace_mapping', None)
    if mapping is not None and mapping.dspace_status in DSPACE_WITHHELD_STATUSES:
        return jsonify({
            'error': 'This record is restricted in its holding repository and cannot be restored here.',
            'repository_status': mapping.dspace_status,
        }), 409

    publication.deleted_at = None
    publication.deleted_by = None
    publication.deletion_reason = None
    db.session.add(publication)

    try:
        PublicationAuditTrail.log_change(
            publication_id=publication.id,
            user_id=current_user_id_int,
            action='RESTORE',
            field_name='deleted_at',
            old_value=None,
            new_value=json.dumps({'restored_at': datetime.utcnow().isoformat() + 'Z'}),
            ip_address=request.remote_addr,
            user_agent=request.headers.get('User-Agent'),
        )
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error restoring publication {publication_id}: {e}")
        return jsonify({'error': 'Failed to restore publication'}), 500

    logger.info(
        f"Publication restored: ID={publication_id}, DOCiD={publication.document_docid}, "
        f"user={current_user_id_int}"
    )
    return jsonify({
        'message': 'Publication restored successfully',
        'publication_id': publication_id,
    }), 200


def _tombstone_dto(pub):
    """
    Minimal response shape for a retired (soft-deleted) publication.
    No title/description/children — those would leak the retired metadata
    to crawlers and feed indexers something to keep indexing.
    """
    return {
        'deleted': True,
        'id': pub.id,
        'document_docid': pub.document_docid,
        'deleted_at': pub.deleted_at.isoformat() + 'Z' if pub.deleted_at else None,
        'deletion_reason': pub.deletion_reason,
        # Set when the holding repository (DSpace) restricted, hid or removed
        # the record, so the page can say so instead of "retired by the creator".
        'repository_status': _repository_status_dto(pub),
    }


def _repository_status_dto(pub):
    """
    The record's state in its holding DSpace repository when it is not plainly
    public, e.g. {"status": "withdrawn", "changed_at": ..., "institution": ...}.
    None for public records and for records that did not come from DSpace.
    """
    mapping = getattr(pub, 'dspace_mapping', None)
    if mapping is None or not mapping.dspace_status or mapping.dspace_status == 'public':
        return None
    return {
        'status': mapping.dspace_status,
        'changed_at': mapping.dspace_status_changed_at.isoformat() + 'Z' if mapping.dspace_status_changed_at else None,
        'institution': pub.owner,
    }


def get_active_publication_or_410(pub_id):
    """
    Helper for write/mutate endpoints: fetch a publication or 410 Gone if it
    has been retired. Use in place of Publications.query.get_or_404 wherever
    the route mutates publication state or returns child content.
    """
    pub = Publications.query.get(pub_id)
    if pub is None:
        abort(404, description='Publication not found')
    if pub.deleted_at is not None:
        abort(410, description='Publication has been retired')
    return pub


# ===== VERSIONING ENDPOINTS =====

@publications_bp.route('/my-docids/<int:user_id>', methods=['GET'])
@jwt_required()
@owner_or_admin_required("user_id")
def get_my_docids(user_id):
    """
    Get all published DOCiDs for a user (for parent selector dropdown in version-docid page)
    ---
    tags:
      - Publications
    parameters:
      - name: user_id
        in: path
        type: integer
        required: true
        description: User ID
    responses:
      200:
        description: List of user's DOCiDs
    """
    try:
        publications = Publications.query.filter_by(user_id=user_id).order_by(Publications.published.desc()).all()

        docid_list = []
        for publication in publications:
            docid_list.append({
                'id': publication.id,
                'document_docid': publication.document_docid,
                'document_title': publication.document_title,
                'version_number': publication.version_number,
                'created_at': created_at_of(publication),
                'published': publication.published.isoformat() if publication.published else None  # deprecated: use created_at
            })

        return jsonify(docid_list), 200

    except Exception as e:
        logger.error(f"Error fetching DOCiDs for user {user_id}: {str(e)}")
        return jsonify({'error': 'Failed to fetch DOCiDs'}), 500


@publications_bp.route('/versions/<int:publication_id>', methods=['GET'])
def get_publication_versions(publication_id):
    """
    Get version chain for a publication (parent + all versions)
    ---
    tags:
      - Publications
    parameters:
      - name: publication_id
        in: path
        type: integer
        required: true
        description: Publication ID (can be parent or any version)
    responses:
      200:
        description: Version chain with parent and all versions
      404:
        description: Publication not found
    """
    try:
        publication = Publications.query.get(publication_id)
        if not publication:
            return jsonify({'error': 'Publication not found'}), 404

        # Resolve to root parent (walk up if this is a version itself)
        root_parent = publication
        if publication.parent_id:
            root_parent = Publications.query.get(publication.parent_id)
            if not root_parent:
                root_parent = publication  # parent was deleted, treat as standalone

        # Get all versions of the root parent
        version_records = Publications.query.filter_by(parent_id=root_parent.id).order_by(Publications.version_number.asc()).all()

        parent_data = {
            'id': root_parent.id,
            'document_docid': root_parent.document_docid,
            'document_title': root_parent.document_title,
            'version_number': root_parent.version_number or 1,
            'created_at': created_at_of(root_parent),
            'published': root_parent.published.isoformat() if root_parent.published else None  # deprecated: use created_at
        }

        versions_data = []
        for version_record in version_records:
            versions_data.append({
                'id': version_record.id,
                'document_docid': version_record.document_docid,
                'document_title': version_record.document_title,
                'version_number': version_record.version_number,
                'created_at': created_at_of(version_record),
                'published': version_record.published.isoformat() if version_record.published else None  # deprecated: use created_at
            })

        return jsonify({
            'parent': parent_data,
            'versions': versions_data,
            'total_versions': len(versions_data) + 1  # including parent
        }), 200

    except Exception as e:
        logger.error(f"Error fetching versions for publication {publication_id}: {str(e)}")
        return jsonify({'error': 'Failed to fetch versions'}), 500


@publications_bp.route('/version', methods=['POST'])
@jwt_required()
@database_user_required
def create_version():
    """
    Create a new version of an existing publication.
    Mirrors /publish but requires parentId and auto-computes version_number.
    ---
    tags:
      - Publications
    consumes:
      - multipart/form-data
    parameters:
      - name: parentId
        in: formData
        type: integer
        required: true
        description: Publication ID of the parent DOCiD to version
      - name: documentDocid
        in: formData
        type: string
        required: true
        description: New unique identifier for this version
      - name: documentTitle
        in: formData
        type: string
        required: true
      - name: documentDescription
        in: formData
        type: string
        required: true
      - name: resourceType
        in: formData
        type: string
        required: true
      - name: user_id
        in: formData
        type: integer
        required: true
      - name: owner
        in: formData
        type: string
        required: true
      - name: filesPublications[i][publication_date]
        in: formData
        type: string
        required: false
        description: >
          Each publication file's own date and licence, as on /publish:
          filesPublications[i][publication_date] (optional, never copied from the
          parent) and filesPublications[i][license_id] (optional).
      - name: rightsDeclaration
        in: formData
        type: string
        required: false
        description: Must be "true" when any publication file has a licence.
    responses:
      200:
        description: Version created successfully
      400:
        description: Missing required fields
      403:
        description: Not authorized to version this DOCiD
      404:
        description: Parent publication not found
      500:
        description: Server error
    """
    try:
        logger.info(f"=== START: Create Version Request at {datetime.now()} ===")

        # --- Extract parent_id ---
        parent_id_str = request.form.get('parentId')
        if not parent_id_str:
            return jsonify({'message': 'Missing required field: parentId'}), 400

        try:
            parent_id = int(parent_id_str)
        except ValueError:
            return jsonify({'message': 'parentId must be an integer'}), 400

        # --- Validate parent exists ---
        parent_publication = Publications.query.get(parent_id)
        if not parent_publication:
            return jsonify({'message': f'Parent publication {parent_id} not found'}), 404

        # --- Extract and validate common fields ---
        document_docid = request.form.get('documentDocid')
        document_title = request.form.get('documentTitle')
        document_description = sanitize_rich_text(request.form.get('documentDescription'))
        resource_type = request.form.get('resourceType')
        user_id = g.current_user.user_id
        doi = coerce_real_doi(clean_undefined_string(request.form.get('doi')))
        owner = g.current_user.full_name or g.current_user.email
        publication_poster = request.files.get('publicationPoster')
        avatar = clean_undefined_string(request.form.get('avatar'))

        missing_fields = []
        if not document_docid:
            missing_fields.append('documentDocid')
        if not document_title:
            missing_fields.append('documentTitle')
        if not document_description:
            missing_fields.append('documentDescription')
        if not resource_type:
            missing_fields.append('resourceType')
        if missing_fields:
            return jsonify({'message': f'Missing required fields: {", ".join(missing_fields)}'}), 400

        # Each publication file's date (optional) and licence (required), plus the
        # rights declaration, as on /publish. Nothing is copied from the parent.
        file_values, file_error = _read_file_dates_and_licenses()
        if file_error:
            return file_error

        try:
            resource_type = int(resource_type)
        except ValueError:
            return jsonify({'message': f"Invalid resource type '{resource_type}'."}), 400

        resource_type_obj = ResourceTypes.query.filter_by(id=resource_type).first()
        if not resource_type_obj:
            return jsonify({'message': f"Invalid resource type '{resource_type}'."}), 400
        resource_type_id = resource_type_obj.id

        user = g.current_user

        # Enforce the account-category allowlist on the version's resource type.
        if not is_resource_type_allowed(user, resource_type_id):
            logger.warning(f"User {user_id} not permitted to mint resource type {resource_type_id}")
            return jsonify({'message': 'Resource type not permitted for your account'}), 403

        location_values, location_error = _read_new_location(resource_type_obj)
        if location_error:
            return location_error

        # --- Owner check: only parent owner can create versions ---
        if parent_publication.user_id != user_id:
            logger.warning(f"User {user_id} attempted to version publication {parent_id} owned by user {parent_publication.user_id}")
            return jsonify({'message': 'You can only create versions of your own DOCiDs'}), 403

        # --- Resolve root parent (flat chain: all versions point to original v1) ---
        root_parent_id = parent_id
        if parent_publication.parent_id:
            root_parent_id = parent_publication.parent_id
            logger.info(f"Resolved to root parent: {root_parent_id} (selected parent {parent_id} is itself a version)")

        # --- Auto-compute version number ---
        max_version = db.session.query(func.max(Publications.version_number)).filter_by(parent_id=root_parent_id).scalar() or 0
        # Also check root parent's own version_number
        root_parent = Publications.query.get(root_parent_id)
        if root_parent and root_parent.version_number and root_parent.version_number > max_version:
            max_version = root_parent.version_number
        new_version_number = max(max_version, 1) + 1

        logger.info(f"Versioning publication {root_parent_id}: new version_number = {new_version_number}")

        # --- Backfill parent version_number if null ---
        if root_parent and root_parent.version_number is None:
            root_parent.version_number = 1
            logger.info(f"Backfilled root parent {root_parent_id} with version_number=1")

        # --- Handle file uploads ---
        publication_poster_url = None
        if publication_poster:
            poster_filename = publication_poster.filename
            publication_poster.save(f'uploads/{poster_filename}')
            base_url = (Config.APPLICATION_BASE_URL or '').rstrip('/')
            publication_poster_url = f'{base_url}/uploads/{poster_filename}'

        # --- Create the versioned publication record ---
        publication = Publications(
            user_id=user_id,
            document_docid=document_docid,
            document_title=document_title,
            document_description=document_description,
            owner=owner,
            doi='',  # New versions don't inherit DOI — assigned independently later
            resource_type_id=resource_type_id,
            avatar=avatar,
            publication_poster_url=publication_poster_url,
            parent_id=root_parent_id,
            version_number=new_version_number
        )
        if location_values:
            publication.location = PublicationLocation(**location_values)
        db.session.add(publication)
        db.session.flush()
        publication_id = publication.id
        logger.info(f"Version publication created with ID: {publication_id}")

        # Schedule CORDRA push (new version gets its own handle)
        try:
            from app.tasks import push_to_cordra_async
            push_to_cordra_async.apply_async(args=[publication_id], countdown=60)
            logger.info(f"Scheduled CORDRA push for version publication {publication_id}")
        except ImportError:
            logger.warning("Celery not configured. CORDRA push will need manual run")

        # --- Save sub-entities (same as /publish) ---

        # Save PublicationFiles records
        files_publications = []
        index = 0
        while True:
            file_title = request.form.get(f'filesPublications[{index}][title]')
            if file_title is None:
                break

            file_description = sanitize_rich_text(clean_undefined_string(request.form.get(f'filesPublications[{index}][description]')))
            publication_type = request.form.get(f'filesPublications[{index}][publication_type]')
            file_type = request.form.get(f'filesPublications[{index}][file_type]')
            identifier = request.form.get(f'filesPublications[{index}][identifier]')
            generated_identifier = request.form.get(f'filesPublications[{index}][generated_identifier]')
            file = request.files.get(f'filesPublications_{index}_file')

            video_url = request.form.get(f'filesPublications[{index}][video_url]', '').strip()
            file_url = ''
            file_name = ''
            checksum_fields = external_checksum_fields()
            if file:
                file_name, saved_path, file_url = _save_upload_collision_safe(file)
                checksum_fields = checksum_fields_for_upload(saved_path, file_url)
            elif video_url:
                file_url = video_url
                file_name = 'external_video'

            pub_file = PublicationFiles(
                publication_id=publication_id,
                title=file_title,
                description=file_description or '',
                publication_type_id=int(publication_type) if publication_type else 1,
                file_name=file_name,
                file_type='video/external' if video_url and not file else (file_type or ''),
                file_url=file_url,
                identifier=identifier or '',
                generated_identifier=generated_identifier or '',
                **_file_columns(file_values[index]),
                **checksum_fields
            )
            db.session.add(pub_file)
            files_publications.append(pub_file)
            index += 1

        # Save PublicationDocuments records
        files_documents = []
        index = 0
        while True:
            doc_title = request.form.get(f'filesDocuments[{index}][title]')
            if doc_title is None:
                break

            doc_description = sanitize_rich_text(clean_undefined_string(request.form.get(f'filesDocuments[{index}][description]')))
            doc_type = request.form.get(f'filesDocuments[{index}][publication_type]')
            doc_identifier = request.form.get(f'filesDocuments[{index}][identifier]')
            doc_generated_identifier = request.form.get(f'filesDocuments[{index}][generated_identifier]')
            doc_rrid = (request.form.get(f'filesDocuments[{index}][rrid]') or '').strip() or None
            doc_file = request.files.get(f'filesDocuments_{index}_file')
            doc_video_url = request.form.get(f'filesDocuments[{index}][video_url]', '').strip()

            doc_file_url = ''
            doc_checksum_fields = external_checksum_fields()
            if doc_file:
                doc_filename, doc_saved_path, doc_file_url = _save_upload_collision_safe(doc_file)
                doc_checksum_fields = checksum_fields_for_upload(doc_saved_path, doc_file_url)
            elif doc_video_url:
                doc_file_url = doc_video_url

            pub_doc = PublicationDocuments(
                publication_id=publication_id,
                title=doc_title,
                description=doc_description or '',
                publication_type_id=int(doc_type) if doc_type else 1,
                file_url=doc_file_url,
                identifier_type_id=int(doc_identifier) if doc_identifier else None,
                generated_identifier=doc_generated_identifier or '',
                rrid=doc_rrid,
                **doc_checksum_fields
            )
            db.session.add(pub_doc)
            files_documents.append(pub_doc)
            index += 1

        # Save Creators
        index = 0
        while True:
            creator_family = request.form.get(f'creators[{index}][family_name]')
            if creator_family is None:
                break

            creator_given = request.form.get(f'creators[{index}][given_name]')
            creator_identifier = clean_undefined_string(request.form.get(f'creators[{index}][orcid_id]'))
            creator_identifier_type = clean_undefined_string(request.form.get(f'creators[{index}][identifier]'))
            creator_role = request.form.get(f'creators[{index}][role]')
            creator_affiliation = request.form.get(f'creators[{index}][affiliation]') or None

            creator = PublicationCreators(
                publication_id=publication_id,
                family_name=creator_family,
                given_name=creator_given or '',
                identifier=creator_identifier or '',
                identifier_type=creator_identifier_type or '',
                role_id=creator_role or '',
                affiliation=creator_affiliation
            )
            db.session.add(creator)
            index += 1

        # Save Organizations (ROR)
        index = 0
        while True:
            org_name = request.form.get(f'organizationRor[{index}][name]')
            if org_name is None:
                break

            org = PublicationOrganization(
                publication_id=publication_id,
                name=org_name,
                type=request.form.get(f'organizationRor[{index}][type]') or '',
                other_name=clean_undefined_string(request.form.get(f'organizationRor[{index}][other_name]')) or '',
                country=request.form.get(f'organizationRor[{index}][country]') or '',
                identifier=clean_undefined_string(request.form.get(f'organizationRor[{index}][ror_id]')) or '',
                identifier_type='ror',
                rrid=(request.form.get(f'organizationRor[{index}][rrid]') or '').strip() or None
            )
            db.session.add(org)
            index += 1

        # Save Organizations (ISNI)
        index = 0
        while True:
            org_name = request.form.get(f'organizationIsni[{index}][name]')
            if org_name is None:
                break

            org = PublicationOrganization(
                publication_id=publication_id,
                name=org_name,
                type=request.form.get(f'organizationIsni[{index}][type]') or '',
                other_name=clean_undefined_string(request.form.get(f'organizationIsni[{index}][other_name]')) or '',
                country=request.form.get(f'organizationIsni[{index}][country]') or '',
                identifier=clean_undefined_string(request.form.get(f'organizationIsni[{index}][isni_id]')) or '',
                identifier_type='isni',
                rrid=(request.form.get(f'organizationIsni[{index}][rrid]') or '').strip() or None
            )
            db.session.add(org)
            index += 1

        # Save Organizations (Ringgold)
        index = 0
        while True:
            org_name = request.form.get(f'organizationRinggold[{index}][name]')
            if org_name is None:
                break

            org = PublicationOrganization(
                publication_id=publication_id,
                name=org_name,
                type=request.form.get(f'organizationRinggold[{index}][type]') or '',
                other_name=clean_undefined_string(request.form.get(f'organizationRinggold[{index}][other_name]')) or '',
                country=request.form.get(f'organizationRinggold[{index}][country]') or '',
                identifier=clean_undefined_string(request.form.get(f'organizationRinggold[{index}][ringgold_id]')) or '',
                identifier_type='ringgold',
                rrid=(request.form.get(f'organizationRinggold[{index}][rrid]') or '').strip() or None
            )
            db.session.add(org)
            index += 1

        # Save Funders
        index = 0
        while True:
            funder_name = request.form.get(f'funders[{index}][name]')
            if funder_name is None:
                break

            funder = PublicationFunders(
                publication_id=publication_id,
                name=funder_name,
                type=request.form.get(f'funders[{index}][type]') or '',
                funder_type_id=int(request.form.get(f'funders[{index}][type]') or 1),
                other_name=clean_undefined_string(request.form.get(f'funders[{index}][other_name]')) or '',
                country=request.form.get(f'funders[{index}][country]') or '',
                identifier=clean_undefined_string(request.form.get(f'funders[{index}][ror_id]')) or '',
                identifier_type='ror'
            )
            db.session.add(funder)
            index += 1

        # Save Projects
        index = 0
        while True:
            project_title = request.form.get(f'projects[{index}][title]')
            if project_title is None:
                break

            project_description = sanitize_rich_text(clean_undefined_string(request.form.get(f'projects[{index}][description]')))
            project_raid_id = clean_undefined_string(request.form.get(f'projects[{index}][raid_id]'))

            project = PublicationProjects(
                publication_id=publication_id,
                title=project_title,
                description=project_description or '',
                raid_id=project_raid_id or '',
                identifier=build_raid_link(project_raid_id) if project_raid_id else '',
                identifier_type='raid' if project_raid_id else ''
            )
            db.session.add(project)
            index += 1

        # Save Research Resources (RRIDs)
        index = 0
        while True:
            rrid_value = request.form.get(f'researchResources[{index}][rrid]')
            if rrid_value is None:
                break

            rrid_name = request.form.get(f'researchResources[{index}][rrid_name]')
            rrid_description = clean_undefined_string(request.form.get(f'researchResources[{index}][rrid_description]'))
            rrid_resource_type = request.form.get(f'researchResources[{index}][rrid_resource_type]')
            rrid_url = request.form.get(f'researchResources[{index}][rrid_url]')
            resolved_json_str = request.form.get(f'researchResources[{index}][resolved_json]')

            resolved_json = None
            if resolved_json_str:
                try:
                    resolved_json = json.loads(resolved_json_str)
                except (json.JSONDecodeError, TypeError):
                    pass

            rrid_record = DocidRrid(
                entity_type='publication',
                entity_id=publication_id,
                rrid=rrid_value,
                rrid_name=rrid_name,
                rrid_description=rrid_description,
                rrid_resource_type=rrid_resource_type,
                rrid_url=rrid_url,
                resolved_json=resolved_json,
                last_resolved_at=datetime.utcnow(),
            )
            db.session.add(rrid_record)
            index += 1

        if _licensed_files(file_values):
            _add_rights_declaration(publication_id, user_id, rights_declaration_record(
                _licensed_files(file_values)))

        # Commit all changes
        db.session.commit()

        logger.info(f"=== SUCCESS: Version {new_version_number} created for parent {root_parent_id} with publication ID: {publication_id} ===")

        return jsonify({
            'message': 'Version created successfully',
            'publication_id': publication_id,
            'parent_id': root_parent_id,
            'version_number': new_version_number,
            'document_docid': publication.document_docid
        }), 200

    except Exception as e:
        logger.error(f"=== ERROR: Failed to create version ===")
        logger.error(f"Error: {str(e)}", exc_info=True)
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


# ----------------------------------------------------------------------------
# Sitemap feed endpoints (Google Scholar discoverability)
# ----------------------------------------------------------------------------
#
# Lightweight, cacheable endpoints consumed by the Next.js sitemap route
# handlers (frontend/src/app/sitemap.xml/route.js and
# frontend/src/app/sitemaps/[slug]/route.js). They avoid paginating through
# the full /publications list to build sitemap XML.

@publications_bp.route('/sitemap/months', methods=['GET'])
def sitemap_months():
    """Return [{year, month, count}] for every year+month that has at least
    one published DOCiD. Used to build the sitemap index."""
    try:
        rows = (
            db.session.query(
                func.extract('year', Publications.published).label('year'),
                func.extract('month', Publications.published).label('month'),
                func.count(Publications.id).label('count'),
            )
            .filter(Publications.published.isnot(None))
            .filter(Publications.document_docid.isnot(None))
            # Retired (tombstoned) records return 200 + noindex; advertising them
            # here only earns "Excluded by noindex" and wastes crawl budget.
            .filter(Publications.deleted_at.is_(None))
            .group_by('year', 'month')
            .order_by(desc('year'), desc('month'))
            .all()
        )
        data = [
            {'year': int(r.year), 'month': int(r.month), 'count': int(r.count)}
            for r in rows
        ]
        resp = jsonify(data)
        resp.headers['Cache-Control'] = 'public, max-age=3600'
        return resp
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@publications_bp.route('/sitemap', methods=['GET'])
def sitemap_feed():
    """Return [{docid, updated_at}] for one year+month. Used to build the
    per-month <urlset> sitemap. Caps results at 10k per call."""
    try:
        year = request.args.get('year', type=int)
        month = request.args.get('month', type=int)
        if not year or not month or month < 1 or month > 12:
            return jsonify({'error': 'year and month query params are required'}), 400

        rows = (
            db.session.query(
                Publications.document_docid,
                Publications.document_title,
                Publications.updated_at,
                Publications.published,
            )
            .filter(Publications.document_docid.isnot(None))
            # Exclude retired records — see sitemap_months.
            .filter(Publications.deleted_at.is_(None))
            .filter(func.extract('year', Publications.published) == year)
            .filter(func.extract('month', Publications.published) == month)
            .order_by(desc(Publications.published))
            .limit(10000)
            .all()
        )

        def _iso(dt):
            if not dt:
                return None
            try:
                return dt.isoformat()
            except Exception:
                return None

        data = [
            {
                'docid': r.document_docid,
                'title': r.document_title,
                'updated_at': _iso(r.updated_at) or _iso(r.published),
            }
            for r in rows
        ]
        resp = jsonify(data)
        resp.headers['Cache-Control'] = 'public, max-age=3600'
        return resp
    except Exception as e:
        return jsonify({'error': str(e)}), 500

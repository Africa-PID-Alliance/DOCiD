from flask import Blueprint, jsonify, request, current_app
from flask_jwt_extended import jwt_required
from app.authz import admin_required, database_user_required
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from functools import wraps
import logging
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional
import requests
from datetime import datetime, timedelta
import time

# https://api.demo.raid.org.au/swagger-ui/index.html#/

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('raid_api.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Initialize rate limiter
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["200 per day", "50 per hour"]
)

# Blueprint definition
raid_bp = Blueprint("raid", __name__, url_prefix="/api/v1/raid")

# Configuration constants
import os
from dotenv import load_dotenv

load_dotenv()

RAID_CONFIG = {
    # Lookups: the public, read-only RAiD Federation API (https://docs.api.raid.org/).
    # No credentials; demo equivalent is https://api.demo.raid.org/raid/
    'LOOKUP_URL': os.getenv('RAID_LOOKUP_URL') or "https://api.raid.org/raid/",
    # Minting: the authenticated API of the service point (needs the credentials below)
    'API_URL': os.getenv('RAID_API_URL', "https://api.demo.raid.org.au/raid/"),
    'TOKEN_URL': os.getenv('RAID_TOKEN_URL', "https://iam.demo.raid.org.au/realms/raid/protocol/openid-connect/token"),
    'GRANT_TYPE': os.getenv('RAID_GRANT_TYPE', "password"),
    'CLIENT_ID': os.getenv('RAID_CLIENT_ID'),
    'CLIENT_SECRET': os.getenv('RAID_CLIENT_SECRET'),
    'USERNAME': os.getenv('RAID_USERNAME'),
    'PASSWORD': os.getenv('RAID_PASSWORD')
}

class TokenManager:
    """
    Manages access tokens for the RAiD API.

    Methods:
        - is_token_valid: Checks if the current token is valid and not expired.
        - update_token: Updates the token and expiry time.
        - get_token: Returns the current valid token if available.
    """
    def __init__(self):
        self.access_token = None
        self.token_expiry = None

    def is_token_valid(self) -> bool:
        """
        Check if the current token is valid and not expired.

        Returns:
            bool: True if valid, False otherwise.
        """
        if not self.access_token or not self.token_expiry:
            return False
        return datetime.now() < self.token_expiry - timedelta(minutes=5)

    def update_token(self, token_data: Dict):
        """
        Update the access token and its expiry time.

        Args:
            token_data (Dict): The token data from the API response.
        """
        self.access_token = token_data['access_token']
        self.token_expiry = datetime.now() + timedelta(seconds=token_data['expires_in'])
        logger.info("Token updated successfully")

    def get_token(self) -> Optional[str]:
        """
        Get the current valid token if available.

        Returns:
            str: The current valid token or None.
        """
        return self.access_token if self.is_token_valid() else None

# Create global token manager instance
token_manager = TokenManager()

RAID_PATTERNS = {
    'prefix': re.compile(r'^10\.\d{4,}$'),
    'suffix': re.compile(r'^[a-zA-Z0-9\-_]{1,30}$')
}

class RAIDValidationError(Exception):
    """Custom exception for RAID validation errors."""
    pass

def validate_raid_identifier(prefix: str, suffix: str) -> bool:
    """
    Validates the RAID identifier format.

    Args:
        prefix (str): The RAID prefix (e.g., "10.1234").
        suffix (str): The RAID suffix (e.g., "abcd1234").

    Returns:
        bool: True if valid.

    Raises:
        RAIDValidationError: If the prefix or suffix is invalid.
    """
    if not RAID_PATTERNS['prefix'].match(prefix):
        raise RAIDValidationError(f"Invalid RAID prefix format: {prefix}")
    if not RAID_PATTERNS['suffix'].match(suffix):
        raise RAIDValidationError(f"Invalid RAID suffix format: {suffix}")
    return True

def fetch_new_token() -> Optional[str]:
    """
    Fetch a new access token from the RAiD API.

    Returns:
        str: The new access token or None if the request fails.
    """
    try:
        data = {
            'grant_type': RAID_CONFIG['GRANT_TYPE'],
            'client_id': RAID_CONFIG['CLIENT_ID'],
            'client_secret': RAID_CONFIG['CLIENT_SECRET'],
            'username': RAID_CONFIG['USERNAME'],
            'password': RAID_CONFIG['PASSWORD']
        }
        headers = {'Content-Type': 'application/x-www-form-urlencoded'}

        response = requests.post(
            RAID_CONFIG['TOKEN_URL'],
            headers=headers,
            data=data,
            timeout=10
        )

        if response.status_code == 200:
            token_data = response.json()
            token_manager.update_token(token_data)
            return token_data['access_token']
        else:
            logger.error(f"Token fetch failed with status {response.status_code}: {response.text}")
            return None

    except requests.exceptions.RequestException as e:
        logger.error(f"Token fetch failed: {str(e)}")
        return None

def ensure_valid_token() -> Optional[str]:
    """
    Ensure there is a valid access token, fetching a new one if needed.

    Returns:
        str: The valid access token or None.
    """
    token = token_manager.get_token()
    if not token:
        token = fetch_new_token()
    return token

def log_api_request(func):
    """
    Decorator to log API requests with detailed information.

    Args:
        func (function): The function to wrap.

    Returns:
        function: The wrapped function.
    """
    @wraps(func)
    def wrapper(*args, **kwargs):
        start_time = time.time()
        request_id = f"req_{int(start_time * 1000)}"

        logger.info(f"Request {request_id} started - Endpoint: {request.endpoint}")
        logger.info(f"Request {request_id} params: {request.args}")

        try:
            result = func(*args, **kwargs)
            duration = time.time() - start_time
            logger.info(f"Request {request_id} completed in {duration:.2f}s")
            return result
        except Exception as e:
            duration = time.time() - start_time
            logger.error(f"Request {request_id} failed after {duration:.2f}s: {str(e)}")
            raise
    return wrapper

@raid_bp.route('/get-access-token', methods=['POST'])
@jwt_required()
@admin_required
@limiter.limit("5 per minute")
@log_api_request
def request_raid_token():
    """
    Request a new access token from the RAiD API.

    ---
    tags:
      - RAiD
    responses:
      200:
        description: Successfully retrieved a new access token.
        content:
          application/json:
            schema:
              type: object
              properties:
                access_token:
                  type: string
                  description: The newly generated access token.
      500:
        description: Failed to fetch a new access token.
    """
    token = fetch_new_token()
    if token:
        return jsonify({'access_token': token}), 200
    return jsonify({'error': 'Failed to obtain access token'}), 500
  
  
@raid_bp.route('/get-raid', methods=['GET'])
@limiter.limit("100 per hour")
@log_api_request
def get_raid():
    """
    Retrieve RAID data using the full RAID URL.

    ---
    tags:
      - RAiD
    parameters:
      - name: raid_url
        in: query
        required: true
        schema:
          type: string
          description: The RAiD, as "10.26259/0e59e9a5" or "https://raid.org/10.26259/0e59e9a5".
    responses:
      200:
        description: Successfully retrieved RAID data.
      400:
        description: Invalid RAID identifier or URL.
      404:
        description: Not in the Federation API (embargoed, or minted in the last day).
      502:
        description: The Federation API failed or could not be reached.
    """
    try:
        # Get the full RAID URL from query parameters
        raid_url = request.args.get('raid_url')
        if not raid_url:
            return jsonify({'error': 'raid_url parameter is required'}), 400

        # Extract prefix and suffix using regex - handle multiple formats
        import re
        
        # Try different patterns
        patterns = [
            r'/raids/(?P<prefix>\d+\.\d+)/(?P<suffix>[a-zA-Z0-9]+)',  # Original format: /raids/10.123/abc
            r'(?P<prefix>\d+\.\d+)/(?P<suffix>[a-zA-Z0-9]+)/?$',       # Just the identifier: 10.123/abc (with optional trailing slash)
            r'raid\.org\.au/raids/(?P<prefix>\d+\.\d+)/(?P<suffix>[a-zA-Z0-9]+)', # raid.org.au format
            r'raid\.org/(?P<prefix>\d+\.\d+)/(?P<suffix>[a-zA-Z0-9]+)' # raid.org format
        ]
        
        match = None
        for pattern in patterns:
            match = re.search(pattern, raid_url)
            if match:
                break
        
        if not match:
            return jsonify({'error': 'Invalid RAID URL format. Expected formats: 10.12345/abc123, https://raid.org/10.12345/abc123, or https://app.demo.raid.org.au/raids/10.12345/abc123'}), 400

        prefix = match.group('prefix')
        suffix = match.group('suffix')

        # Validate the extracted RAID identifier
        validate_raid_identifier(prefix, suffix)

        # The Federation API is public: no token. It serves open-access RAiDs
        # only, refreshed once a day, so a RAiD minted today may 404 until tomorrow.
        api_url = f"{RAID_CONFIG['LOOKUP_URL'].rstrip('/')}/{prefix}/{suffix}"
        logger.info(f"Making request to {api_url}")
        response = requests.get(api_url, headers={"Accept": "application/json"}, timeout=10)

        if response.status_code == 200:
            return jsonify(response.json()), 200
        if response.status_code == 404:
            return jsonify({'error': (
                f'RAiD {prefix}/{suffix} was not found. It may be embargoed, or too new: '
                'new RAiDs can take up to a day to appear.'
            )}), 404
        try:
            upstream_message = response.json().get('message')
        except ValueError:
            upstream_message = None
        logger.error(f"RAiD lookup failed with status {response.status_code}: {response.text[:500]}")
        return jsonify({'error': upstream_message or 'RAiD lookup failed'}), (
            400 if response.status_code == 400 else 502
        )

    except RAIDValidationError as e:
        logger.error(f"RAID validation error: {str(e)}")
        return jsonify({'error': str(e)}), 400
    except requests.exceptions.RequestException as e:
        logger.error(f"Request error: {str(e)}")
        return jsonify({'error': str(e)}), 500
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        return jsonify({'error': 'Internal server error'}), 500

# --- Search (Federation API GET /raid/) ---------------------------------------------

PRIMARY_TITLE_TYPE = 'https://vocabulary.raid.org/title.type.schema/5'
PRIMARY_DESCRIPTION_TYPE = 'https://vocabulary.raid.org/description.type.schema/318'
SEARCH_RESULT_LIMIT = 10
CONTRIBUTOR_RESULT_LIMIT = 20
MAX_CONTRIBUTOR_ORCIDS = 10
FEDERATION_PAGE_SIZE = 100  # the Federation API's maximum page size
ORCID_PATTERN = re.compile(r'(\d{4}-\d{4}-\d{4}-\d{3}[\dX])', re.IGNORECASE)
WORD_PATTERN = re.compile(r'\w+')


class RaidSearchError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _federation_search(params):
    """
    Fetch one page (up to 100) of open-access RAiDs from GET /raid/.

    Returns (records, total_count). Raises RaidSearchError with the HTTP status
    DOCiD should answer with: 400 when RAiD rejected the input, 502 otherwise.
    """
    search_url = f"{RAID_CONFIG['LOOKUP_URL'].rstrip('/')}/"
    try:
        response = requests.get(
            search_url,
            params={**params, 'limit': FEDERATION_PAGE_SIZE},
            headers={"Accept": "application/json"},
            timeout=15,
        )
    except requests.exceptions.RequestException as e:
        logger.error(f"RAiD search request failed: {str(e)}")
        raise RaidSearchError('RAiD search is unavailable right now. Please try again shortly.', 502)

    if response.status_code == 200:
        body = response.json()
        return body.get('raids') or [], body.get('totalCount') or 0

    try:
        upstream_message = response.json().get('message')
    except ValueError:
        upstream_message = None
    logger.error(f"RAiD search failed with status {response.status_code}: {response.text[:500]}")
    raise RaidSearchError(
        upstream_message or 'RAiD search failed',
        400 if response.status_code == 400 else 502,
    )


def _pick_text(entries, primary_type):
    """The current primary title/description, else the first one."""
    entries = entries or []
    for entry in entries:
        if (entry.get('type') or {}).get('id') == primary_type and not entry.get('endDate'):
            return entry.get('text') or ''
    return (entries[0].get('text') or '') if entries else ''


def _summarise_raid(record):
    """The few fields the Add Project dialog shows, from a full RAiD record."""
    link = (record.get('identifier') or {}).get('id') or ''
    dates = record.get('date') or {}
    return {
        'raid_id': re.sub(r'^https?://[^/]+/', '', link),
        'link': link,
        'title': _pick_text(record.get('title'), PRIMARY_TITLE_TYPE),
        'description': _pick_text(record.get('description'), PRIMARY_DESCRIPTION_TYPE),
        'start_date': dates.get('startDate'),
        'end_date': dates.get('endDate'),
    }


def _fold(text):
    """Lower-case and strip accents, the way RAiD's keyword search compares words."""
    decomposed = unicodedata.normalize('NFKD', text or '')
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _match_score(summary, query_words, query_phrase):
    """
    RAiD returns keyword matches unranked (any one word is enough), so rank them:
    the whole phrase in the title first, then the most query words in the title,
    then words found only in the description.
    """
    title = _fold(summary['title'])
    title_words = set(WORD_PATTERN.findall(title))
    description_words = set(WORD_PATTERN.findall(_fold(summary['description'])))
    title_as_words = f" {' '.join(WORD_PATTERN.findall(title))} "
    score = 100 if query_phrase and f' {query_phrase} ' in title_as_words else 0
    score += 10 * len(query_words & title_words)
    score += len(query_words & description_words)
    return score


@raid_bp.route('/search', methods=['GET'])
@limiter.limit("300 per hour")
@log_api_request
def search_raids():
    """
    Search open-access RAiDs by words in their title or description.

    ---
    tags:
      - RAiD
    parameters:
      - name: q
        in: query
        required: true
        schema:
          type: string
          description: At least 3 characters, e.g. "prepayment meters".
    responses:
      200:
        description: Up to 10 best matches, best first, and how many RAiDs matched in total.
      400:
        description: Query too short or too long, or rejected by RAiD.
      502:
        description: The Federation API failed or could not be reached.
    """
    query = ' '.join((request.args.get('q') or '').split())
    if len(query) < 3:
        return jsonify({'error': 'Type at least 3 characters to search RAiDs'}), 400
    if len(query) > 200:
        return jsonify({'error': 'Search text can be at most 200 characters'}), 400

    query_words = set(WORD_PATTERN.findall(_fold(query)))
    query_phrase = ' '.join(WORD_PATTERN.findall(_fold(query))) if len(query_words) > 1 else ''

    try:
        records, total_count = _federation_search({'q': query})
        # Matching any word can exceed one page; the exact phrase finds the
        # RAiD the researcher most likely means even when it is past page one.
        if total_count > len(records) and query_phrase and '"' not in query:
            phrase_records, _ = _federation_search({'q': f'"{query}"'})
            records = phrase_records + records
    except RaidSearchError as e:
        return jsonify({'error': e.message}), e.status_code

    summaries_by_link = {}
    for record in records:
        summary = _summarise_raid(record)
        if summary['link'] and summary['link'] not in summaries_by_link:
            summaries_by_link[summary['link']] = summary

    ranked = sorted(
        summaries_by_link.values(),
        key=lambda summary: _match_score(summary, query_words, query_phrase),
        reverse=True,
    )
    return jsonify({'results': ranked[:SEARCH_RESULT_LIMIT], 'total': total_count}), 200


def _raids_for_orcid(orcid):
    try:
        records, _ = _federation_search({'orcid': orcid})
        return orcid, records, None
    except RaidSearchError as e:
        return orcid, [], e


@raid_bp.route('/by-contributor', methods=['GET'])
@limiter.limit("300 per hour")
@log_api_request
def raids_by_contributor():
    """
    Open-access RAiDs that list any of the given ORCIDs as a contributor.

    ---
    tags:
      - RAiD
    parameters:
      - name: orcid
        in: query
        required: true
        schema:
          type: array
          items:
            type: string
        description: Repeat for each creator (bare or https://orcid.org/ form); at most 10 are used.
    responses:
      200:
        description: RAiDs shared by the most creators first, each with the ORCIDs it lists.
      400:
        description: No valid ORCID given.
      502:
        description: The Federation API failed or could not be reached.
    """
    orcids = []
    for value in request.args.getlist('orcid'):
        match = ORCID_PATTERN.search(value or '')
        if match and match.group(1).upper() not in orcids:
            orcids.append(match.group(1).upper())
    if not orcids:
        return jsonify({'error': 'Give at least one ORCID, e.g. 0000-0002-1825-0097'}), 400
    orcids = orcids[:MAX_CONTRIBUTOR_ORCIDS]

    with ThreadPoolExecutor(max_workers=min(5, len(orcids))) as pool:
        outcomes = list(pool.map(_raids_for_orcid, orcids))

    failures = [error for _, _, error in outcomes if error]
    if len(failures) == len(outcomes):
        return jsonify({'error': failures[0].message}), failures[0].status_code

    summaries_by_link = {}
    for orcid, records, _ in outcomes:
        for record in records:
            summary = _summarise_raid(record)
            if not summary['link']:
                continue
            entry = summaries_by_link.setdefault(summary['link'], {**summary, 'matched_orcids': []})
            entry['matched_orcids'].append(orcid)

    ranked = sorted(
        summaries_by_link.values(),
        key=lambda summary: (len(summary['matched_orcids']), summary['start_date'] or ''),
        reverse=True,
    )
    return jsonify({
        'results': ranked[:CONTRIBUTOR_RESULT_LIMIT],
        'total': len(ranked),
        'partial': bool(failures),
    }), 200


@raid_bp.route('/mint-raid', methods=['POST'])
@jwt_required()
@database_user_required
@limiter.limit("10 per hour")
@log_api_request
def mint_raid():
    """
    Mint a new RAID (Research Activity Identifier).

    ---
    tags:
      - RAiD
    requestBody:
      required: true
      content:
        application/json:
          schema:
            type: object
            properties:
              identifier:
                type: object
                description: Details about the identifier.
              title:
                type: array
                description: Titles associated with the RAID.
              date:
                type: object
                description: Start and end date.
              description:
                type: array
                description: Descriptions associated with the RAID.
              access:
                type: object
                description: Access details including embargo information.
              alternateUrl:
                type: array
                description: Alternate URLs for the RAID.
              contributor:
                type: array
                description: Contributors for the RAID.
              organisation:
                type: array
                description: Organisations associated with the RAID.
              subject:
                type: array
                description: Subjects associated with the RAID.
              relatedRaid:
                type: array
                description: Related RAIDs.
              relatedObject:
                type: array
                description: Related objects.
              alternateIdentifier:
                type: array
                description: Alternate identifiers for the RAID.
              spatialCoverage:
                type: array
                description: Spatial coverage information.
              traditionalKnowledgeLabel:
                type: array
                description: Traditional knowledge labels.
    responses:
      201:
        description: Successfully minted the RAID.
      400:
        description: Invalid request payload.
      500:
        description: Internal server error.
    """
    try:
        # Validate and parse JSON payload
        data = request.get_json()
        if not data:
            return jsonify({'error': 'Request body is required'}), 400

        token = ensure_valid_token()
        if not token:
            return jsonify({'error': 'Failed to obtain valid access token'}), 500

        # Prepare request to RAID API
        api_url = RAID_CONFIG['API_URL']
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json"
        }

        response = requests.post(api_url, json=data, headers=headers)

        if response.status_code == 201:
            return jsonify(response.json()), 201
        elif response.status_code == 400:
            return jsonify({'error': response.json()}), 400
        else:
            logger.error(f"Failed to mint RAID: {response.text}")
            return jsonify({'error': 'Failed to mint RAID'}), response.status_code

    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        return jsonify({'error': 'Internal server error'}), 500

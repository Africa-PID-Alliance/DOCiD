# app/routes/geonames.py
"""
GeoNames place search for a DOCiD's location (location[geonames_id]).

The form searches a place name ("Nairobi"), the user picks one result, and the
form keeps its geonames_id (and may take its coordinates). GeoNames needs an
account username (GEONAMES_USERNAME, free at geonames.org, with "free web
services" enabled on the account page); its quota is per account, so the
search requires a login and is rate limited.

GeoNames reports errors such as an exhausted quota as HTTP 200 with a
{"status": {"message", "value"}} body, so that body is checked too.
"""
import logging
import os

import requests
from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from app import limiter
from app.utils.locations import geonames_uri, suggest_geonames_scope

logger = logging.getLogger(__name__)

geonames_bp = Blueprint('geonames', __name__, url_prefix='/api/v1/geonames')

DEFAULT_ROWS = 10
MAX_ROWS = 20


def _api_url():
    return (os.getenv('GEONAMES_API_URL') or 'https://secure.geonames.org').rstrip('/')


def _label(*parts):
    """'Nairobi, Nairobi County, Kenya', skipping blanks and repeats."""
    seen = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return ', '.join(seen)


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _place(item):
    geonames_id = item.get('geonameId')
    return {
        'geonames_id': geonames_id,
        'uri': geonames_uri(geonames_id),
        'name': item.get('name'),
        'admin_name': item.get('adminName1') or None,
        'country_name': item.get('countryName') or None,
        'country_code': item.get('countryCode') or None,
        'latitude': _float(item.get('lat')),
        'longitude': _float(item.get('lng')),
        'feature_class': item.get('fcl') or None,
        'feature_code': item.get('fcode') or None,
        'feature_name': item.get('fcodeName') or None,
        'suggested_scope': suggest_geonames_scope(item.get('fcl'), item.get('fcode')),
        'label': _label(item.get('name'), item.get('adminName1'), item.get('countryName')),
    }


@geonames_bp.route('/search', methods=['GET'])
@jwt_required()
@limiter.limit("60 per minute")
def search_places():
    """
    Search GeoNames for a place.
    ---
    tags:
      - GeoNames
    parameters:
      - name: q
        in: query
        type: string
        required: true
        description: Place name, e.g. "Nairobi" or "Kenya Cultural Centre".
      - name: country
        in: query
        type: string
        required: false
        description: Two-letter ISO country code to search within, e.g. KE.
      - name: max_rows
        in: query
        type: integer
        required: false
        description: Results to return, 1-20 (default 10).
    responses:
      200:
        description: >
          {"results": [{geonames_id, uri, name, admin_name, country_name,
          country_code, latitude, longitude, feature_class, feature_code,
          feature_name, suggested_scope, label}]}. suggested_scope (facility,
          complex, locality or null) pre-fills location[geonames_scope].
      400:
        description: Missing or invalid query
      502:
        description: GeoNames failed or refused the request
      503:
        description: GEONAMES_USERNAME is not configured
    """
    query = (request.args.get('q') or '').strip()
    if not query:
        return jsonify({'error': 'q is required'}), 400
    if len(query) > 200:
        return jsonify({'error': 'q must be at most 200 characters'}), 400

    country = (request.args.get('country') or '').strip().upper()
    if country and not (len(country) == 2 and country.isalpha()):
        return jsonify({'error': 'country must be a two-letter ISO code, e.g. KE'}), 400

    try:
        max_rows = int(request.args.get('max_rows') or DEFAULT_ROWS)
    except ValueError:
        return jsonify({'error': 'max_rows must be a number'}), 400
    max_rows = min(max(max_rows, 1), MAX_ROWS)

    username = os.getenv('GEONAMES_USERNAME')
    if not username:
        return jsonify({'error': 'GeoNames search is not configured (GEONAMES_USERNAME is not set)'}), 503

    params = {'q': query, 'maxRows': max_rows, 'style': 'MEDIUM', 'username': username}
    if country:
        params['country'] = country

    try:
        response = requests.get(f'{_api_url()}/searchJSON', params=params, timeout=10)
    except requests.RequestException as e:
        logger.warning(f"GeoNames search failed: {e}")
        return jsonify({'error': 'GeoNames is unreachable'}), 502

    if response.status_code != 200:
        logger.warning(f"GeoNames search returned HTTP {response.status_code}")
        return jsonify({'error': f'GeoNames returned HTTP {response.status_code}'}), 502
    try:
        body = response.json()
    except ValueError:
        return jsonify({'error': 'GeoNames returned an unreadable response'}), 502

    status = body.get('status')
    if status:
        logger.warning(f"GeoNames refused the search: {status}")
        return jsonify({'error': f"GeoNames: {status.get('message') or 'request refused'}"}), 502

    return jsonify({'results': [_place(item) for item in body.get('geonames') or []]}), 200

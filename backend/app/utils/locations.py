"""
Where a DOCiD's physical facility is: a building, site or facility.

A "Physical Facility" DOCiD (a cultural heritage centre, a swimming pool, a
hospital...) is identified by its name (the DOCiD title), what kind of place it
is (facility_type), and where it is: a point (latitude/longitude), a physical
address, or both. Other resource types may carry a location too; only
Physical Facility requires one.

Coordinates are stored as WGS84 decimal degrees, the system GPS uses and every
web map (Google Maps, OpenStreetMap...) can show, so the choice of map is a
display concern only. geonames_id names the GeoNames place it is in, usually
the city or area (most buildings are not in GeoNames); the coordinates
pinpoint the building.

Forms send the location as location[<field>] keys, like filesPublications[i][...].
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from urllib.parse import urlsplit

PHYSICAL_FACILITY_RESOURCE_TYPE = 'Physical Facility'

# Controlled vocabulary for facility_type: (code, label). Provisional until the
# TIB / Hochschule Koblenz partners settle the vocabulary (ISO norm, IPTC...);
# a more specific label from a source registry goes in source_facility_type.
FACILITY_TYPES = (
    ('cultural_heritage_centre', 'Cultural heritage centre'),
    ('heritage_site', 'National Heritage Site'),
    ('museum', 'Museum'),
    ('landmark', 'Landmark'),
    ('library', 'Library'),
    ('archive', 'Archive'),
    ('sports_facility', 'Sports facility'),
    ('swimming_pool', 'Swimming pool'),
    ('sports_hall', 'Sports hall'),
    ('stadium', 'Stadium'),
    ('sports_field', 'Sports field'),
    ('hospital', 'Hospital'),
    ('university_campus', 'University campus'),
    ('research_facility', 'Research facility'),
    ('public_building', 'Public building'),
    ('other', 'Other'),
)
FACILITY_TYPE_LABELS = dict(FACILITY_TYPES)

GEONAMES_URI = 'https://sws.geonames.org/{}/'

# What a location's geonames_id covers (TIB's location spec): the facility
# itself, a site or complex it belongs to, or the city/area it is in.
GEONAMES_SCOPES = ('facility', 'complex', 'locality')

# GeoNames feature classes/codes behind suggest_geonames_scope.
_LOCALITY_FEATURE_CLASSES = ('A', 'P')  # countries, regions, admin areas; cities, towns, villages
_COMPLEX_FEATURE_CODES = ('UNIV', 'AIRP', 'PRK')  # university, airport, park: sites holding several facilities

LOCATION_REQUIRED_MESSAGE = (
    'Location: a Physical Facility needs a location (facility type plus '
    'coordinates or a physical address)'
)

# Free-text fields and their column lengths.
_TEXT_FIELDS = {
    'source_facility_type': 255,
    'physical_address': 500,
}
_FORM_FIELDS = (
    'facility_type', 'latitude', 'longitude', 'geonames_id', 'geonames_scope', 'web_address',
    'public_access', *_TEXT_FIELDS,
)
_COORDINATE_STEP = Decimal('0.000001')  # 6 decimals, about 11 cm
_MAX_GEONAMES_ID = 2_147_483_647  # the Integer column's limit


def requires_location(resource_type):
    """True for the resource type whose DOCiDs must carry a location."""
    return bool(resource_type) and resource_type.resource_type == PHYSICAL_FACILITY_RESOURCE_TYPE


def geonames_uri(geonames_id):
    """The GeoNames URI for an id, or None."""
    return GEONAMES_URI.format(geonames_id) if geonames_id is not None else None


def suggest_geonames_scope(feature_class, feature_code):
    """
    The geonames_scope a GeoNames place most likely has, from its feature
    class and code, for the form to pre-fill; the user can change it.
    None when the place is not clearly one of the three (a river, a mountain...).
    """
    if feature_code in _COMPLEX_FEATURE_CODES:
        return 'complex'
    if feature_class in _LOCALITY_FEATURE_CLASSES:
        return 'locality'
    if feature_class == 'S':  # spots and buildings: stadium, museum, hospital...
        return 'facility'
    return None


def _clean(value):
    """Trimmed string, or None for blank/missing/'undefined'/'null'."""
    if value is None:
        return None
    value = str(value).strip()
    if not value or value.lower() in ('undefined', 'null'):
        return None
    return value


def _coordinate(value, name, limit):
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError(f'{name} must be a number in decimal degrees')
    if not number.is_finite() or not -limit <= number <= limit:
        raise ValueError(f'{name} must be between -{limit} and {limit}')
    return number.quantize(_COORDINATE_STEP, rounding=ROUND_HALF_EVEN)


def _geonames_id(value):
    """A GeoNames id: the number, or a https://sws.geonames.org/<id>/ or geonames.org/<id> link."""
    if value is None:
        return None
    parts = urlsplit(value)
    if parts.netloc:
        host = parts.netloc.lower()
        if not (host == 'geonames.org' or host.endswith('.geonames.org')):
            raise ValueError('geonames_id must be a GeoNames id or a geonames.org link')
        value = next((segment for segment in parts.path.split('/') if segment), '')
    if not value.isdigit() or not 0 < int(value) <= _MAX_GEONAMES_ID:
        raise ValueError('geonames_id must be a GeoNames id or a geonames.org link')
    return int(value)


def _geonames_scope(value, geonames_id):
    """Required with a geonames_id, refused without one."""
    if geonames_id is None:
        if value is not None:
            raise ValueError('geonames_scope needs a geonames_id')
        return None
    if value is None:
        raise ValueError('geonames_scope is required with a geonames_id (facility, complex or locality)')
    value = value.lower()
    if value not in GEONAMES_SCOPES:
        raise ValueError('geonames_scope must be facility, complex or locality')
    return value


def _public_access(value):
    if value is None:
        return None
    lowered = value.lower()
    if lowered in ('true', '1', 'yes'):
        return True
    if lowered in ('false', '0', 'no'):
        return False
    raise ValueError('public_access must be true or false')


def _web_address(value):
    if value is None:
        return None
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        raise ValueError('web_address must be an http(s) URL')
    if len(value) > 500:
        raise ValueError('web_address must be at most 500 characters')
    return value


def parse_location_values(raw):
    """
    Validate one location given as {field: string}.

    Returns the column values for PublicationLocation, or None when every field
    is blank. Raises ValueError naming the first problem.
    """
    raw = {field: _clean(raw.get(field)) for field in _FORM_FIELDS}
    if not any(raw.values()):
        return None

    facility_type = raw['facility_type']
    if facility_type is None:
        raise ValueError('facility_type is required')
    if facility_type not in FACILITY_TYPE_LABELS:
        raise ValueError(f"unknown facility_type '{facility_type}'")

    if (raw['latitude'] is None) != (raw['longitude'] is None):
        raise ValueError('latitude and longitude must be given together')
    latitude = longitude = None
    if raw['latitude'] is not None:
        latitude = _coordinate(raw['latitude'], 'latitude', 90)
        longitude = _coordinate(raw['longitude'], 'longitude', 180)

    values = {
        'facility_type': facility_type,
        'latitude': latitude,
        'longitude': longitude,
        'geonames_id': _geonames_id(raw['geonames_id']),
        'geonames_scope': _geonames_scope(raw['geonames_scope'], raw['geonames_id']),
        'web_address': _web_address(raw['web_address']),
        'public_access': _public_access(raw['public_access']),
    }
    for field, max_length in _TEXT_FIELDS.items():
        if raw[field] is not None and len(raw[field]) > max_length:
            raise ValueError(f'{field} must be at most {max_length} characters')
        values[field] = raw[field]

    if latitude is None and not values['physical_address']:
        raise ValueError('give coordinates (latitude and longitude) or a physical_address')
    return values


def read_location_form(form):
    """
    Read location[<field>] keys from a /publish, /version or /update form.

    Returns (provided, values, error):
      provided -- the form had at least one location[...] key
      values   -- column values, or None when absent or all blank
      error    -- "Location: ..." message, or None
    """
    provided = any(key.startswith('location[') for key in form.keys())
    if not provided:
        return False, None, None
    raw = {field: form.get(f'location[{field}]') for field in _FORM_FIELDS}
    try:
        return True, parse_location_values(raw), None
    except ValueError as e:
        return True, None, f'Location: {e}'


def location_to_dict(location):
    """API shape of a PublicationLocation, or None."""
    if location is None:
        return None
    return {
        'facility_type': location.facility_type,
        'facility_type_label': FACILITY_TYPE_LABELS.get(location.facility_type, location.facility_type),
        'source_facility_type': location.source_facility_type,
        'latitude': float(location.latitude) if location.latitude is not None else None,
        'longitude': float(location.longitude) if location.longitude is not None else None,
        'physical_address': location.physical_address,
        'geonames_id': location.geonames_id,
        'geonames_uri': geonames_uri(location.geonames_id),
        'geonames_scope': location.geonames_scope,
        'web_address': location.web_address,
        'public_access': location.public_access,
    }


def location_to_cordra(location):
    """
    Cordra content block for a PublicationLocation, or None. The point and the
    address use DataCite's geoLocationPoint / geoLocationPlace names.
    """
    data = location_to_dict(location)
    if data is None:
        return None
    block = {
        'facilityType': data['facility_type'],
        'facilityTypeLabel': data['facility_type_label'],
        'sourceFacilityType': data['source_facility_type'],
        'geoLocationPoint': None,
        'geoLocationPlace': data['physical_address'],
        'geoNames': None,
        'webAddress': data['web_address'],
        'publicAccess': data['public_access'],
    }
    if data['latitude'] is not None:
        block['geoLocationPoint'] = {
            'pointLatitude': data['latitude'],
            'pointLongitude': data['longitude'],
        }
    if data['geonames_id'] is not None:
        block['geoNames'] = {'id': data['geonames_id'], 'uri': data['geonames_uri'],
                             'scope': data['geonames_scope']}
    return block

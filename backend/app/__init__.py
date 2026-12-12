# app/__init__.py

import os
import hashlib
import logging
import uuid
from datetime import datetime
from logging.handlers import RotatingFileHandler

from flask import Flask, g, jsonify, request
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_cors import CORS
from flask_jwt_extended import JWTManager, get_jwt_identity
from flask_mailman import Mail
from config import Config
from flasgger import Swagger
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_caching import Cache

db = SQLAlchemy()
migrate = Migrate()
mail = Mail()
jwt = JWTManager()
limiter = Limiter(get_remote_address)

# Create the cache object
cache = Cache()

def create_app(test_config=None):
    
    swagger_config = Swagger.DEFAULT_CONFIG

    # Set a descriptive title for your API documentation
    swagger_config['openapi_version'] = '0.1.2'
    swagger_config['title'] = 'TCC DocID API'
    swagger_config['swagger_ui_bundle_js'] = '//unpkg.com/swagger-ui-dist@3/swagger-ui-bundle.js'
    swagger_config['swagger_ui_standalone_preset_js'] = '//unpkg.com/swagger-ui-dist@3/swagger-ui-standalone-preset.js'
    swagger_config['jquery_js'] = '//unpkg.com/jquery@2.2.4/dist/jquery.min.js'
    swagger_config['swagger_ui_css'] = '//unpkg.com/swagger-ui-dist@3/swagger-ui.css'
    swagger_config['static_url_path'] = '/flasgger_static'
    swagger_config['static_folder'] = '/flasgger_static'
    swagger_config['swagger_ui'] =  True
    
    app = Flask(__name__)

    # Load configurations from config.py
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.config["UPLOADS_DIRECTORY"], exist_ok=True)

    # Hard-fail on unsafe production URL defaults to prevent broken upload links.
    app_base_url = (app.config.get("APPLICATION_BASE_URL") or "").strip().lower()
    if os.getenv("FLASK_ENV", "development") == "production" and (
        not app_base_url
        or "localhost" in app_base_url
        or "127.0.0.1" in app_base_url
    ):
        raise RuntimeError(
            "APPLICATION_BASE_URL must be set to a public domain in production."
        )

    # JWT Configuration from environment
    from datetime import timedelta
    app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(seconds=app.config['JWT_ACCESS_TOKEN_EXPIRES'])
    app.config['JWT_REFRESH_TOKEN_EXPIRES'] = timedelta(seconds=app.config['JWT_REFRESH_TOKEN_EXPIRES'])

    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    mail.init_app(app)
    cors_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    CORS(app, origins=[origin.strip() for origin in cors_origins.split(",") if origin.strip()])
    jwt.init_app(app)
    from app.jwt_callbacks import register_jwt_callbacks
    register_jwt_callbacks(jwt)
    limiter.init_app(app)
    
    
    # Cache configuration
    app.config.setdefault('CACHE_TYPE', 'simple')
    app.config.setdefault('CACHE_DEFAULT_TIMEOUT', 300)  # 5 minutes timeout
    
    # Initialize cache
    cache.init_app(app)
    
    # Set up Swagger
    Swagger(app)

    # Define a basic route
    @app.route('/api/v1')
    def index():
        return jsonify("Welcome to the DOCID Integration API :)")

    # Register Blueprints
    from app.routes.auth import auth_bp
    from app.routes.datacite import datacite_bp
    from app.routes.docid import docid_bp
    from app.routes.crossref import crossref_bp
    from app.routes.ror import ror_bp
    from app.routes.raid import raid_bp
    from app.routes.cordoi import cordoi_bp
    from app.routes.orcid import orcid_bp
    from app.routes.publications import publications_bp
    from app.routes.publication_edit import edit_bp as publication_edit_bp
    from app.routes.arks import arks_bp
    from app.routes.cstr import cstr_bp
    from app.routes.smtp import smtp_bp
    from app.routes.uploads import uploads_bp
    from app.routes.doi import doi_bp
    from app.routes.localcontexts import localcontexts_bp
    from app.routes.docs import docs_bp
    from app.routes.comments import comments_bp
    from app.routes.user_profile import user_profile_bp
    from app.routes.analytics import analytics_bp
    from app.routes.isni import isni_bp
    from app.routes.ringgold import ringgold_bp
    from app.routes.dspace import dspace_bp
    from app.routes.dspace_legacy import dspace_legacy_bp
    from app.routes.figshare import figshare_bp
    from app.routes.ojs import ojs_bp
    from app.routes.rrid import rrid_bp
    from app.routes.national_id import national_id_bp
    from app.routes.tenants import tenants_bp
    from app.routes.admin_harvest_sources import admin_harvest_sources_bp
    from app.routes.enrichment import enrichment_bp
    from app.routes.enrichment_generic import enrichment_generic_bp
    from app.routes.verify import verify_bp
    from app.routes.uraas import uraas_bp
    from app.routes.geonames import geonames_bp

    app.register_blueprint(auth_bp, url_prefix='/api/v1/auth')
    app.register_blueprint(datacite_bp, url_prefix='/api/v1/datacite')
    app.register_blueprint(docid_bp, url_prefix='/api/v1/docid')
    app.register_blueprint(crossref_bp, url_prefix='/api/v1/crossref')
    app.register_blueprint(ror_bp, url_prefix='/api/v1/ror')
    app.register_blueprint(raid_bp, url_prefix='/api/v1/raid')
    app.register_blueprint(orcid_bp, url_prefix='/api/v1/orcid')
    app.register_blueprint(cordoi_bp, url_prefix='/api/v1/cordoi')
    app.register_blueprint(publications_bp, url_prefix='/api/v1/publications')
    app.register_blueprint(publication_edit_bp)
    app.register_blueprint(arks_bp, url_prefix='/api/v1/arks')
    app.register_blueprint(cstr_bp, url_prefix='/api/v1/cstr')
    app.register_blueprint(smtp_bp, url_prefix='/api/v1/smtp')
    app.register_blueprint(uploads_bp, url_prefix='/uploads')
    app.register_blueprint(doi_bp, url_prefix='/doi')
    app.register_blueprint(localcontexts_bp,url_prefix='/api/v1/localcontexts')
    app.register_blueprint(docs_bp,url_prefix='/docs')
    app.register_blueprint(comments_bp)
    app.register_blueprint(user_profile_bp, url_prefix='/api/v1/user-profile')
    app.register_blueprint(analytics_bp)
    app.register_blueprint(isni_bp, url_prefix='/api/v1/isni')
    app.register_blueprint(ringgold_bp, url_prefix='/api/v1/ringgold')
    app.register_blueprint(dspace_bp)  # DSpace 7+ integration
    app.register_blueprint(dspace_legacy_bp)  # DSpace 6.x Legacy integration
    app.register_blueprint(figshare_bp)  # Figshare integration
    app.register_blueprint(ojs_bp)  # OJS integration
    app.register_blueprint(rrid_bp, url_prefix='/api/v1/rrid')
    app.register_blueprint(national_id_bp, url_prefix='/api/v1/national-id')
    app.register_blueprint(tenants_bp)  # url_prefix is set on the blueprint itself
    app.register_blueprint(admin_harvest_sources_bp)  # /api/v1/admin/harvest-sources
    app.register_blueprint(enrichment_bp)  # /api/v1/publications/<id>/enrich/openalex
    app.register_blueprint(enrichment_generic_bp)  # /api/v1/publications/<id>/enrich/<source> + /api/v1/harvest/<source>
    app.register_blueprint(verify_bp)  # /api/v1/verify (public integrity verification)
    app.register_blueprint(uraas_bp)  # /api/v1/publications/<id>/related-docids (URAAS keyword overlap)
    app.register_blueprint(geonames_bp)  # /api/v1/geonames/search (place lookup for DOCiD locations)

    # Set up logging
    setup_logging(app)

    # Log requests and responses
    @app.before_request
    def log_request_info():
        if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
            g.mutation_request_id = str(uuid.uuid4())
            g.mutation_payload_sha256 = hashlib.sha256(
                request.get_data(cache=True) or b''
            ).hexdigest()
        app.logger.info(
            "Request: method=%s path=%s remote_addr=%s",
            request.method,
            request.path,
            request.environ.get('HTTP_X_REAL_IP', request.remote_addr),
        )

    @app.after_request
    def log_response_info(response):
        app.logger.info(
            "Response: method=%s path=%s status=%s",
            request.method,
            request.path,
            response.status_code,
        )
        if (
            app.config.get('MUTATION_AUDIT_ENABLED', True)
            and request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}
        ):
            try:
                from app.models import MutationAudit, UserAccount

                request_id = response.headers.get('X-Request-ID') or getattr(
                    g, 'mutation_request_id', str(uuid.uuid4())
                )
                user = getattr(g, 'current_user', None)
                if user is None:
                    try:
                        identity = get_jwt_identity()
                        user = db.session.get(UserAccount, int(identity)) if identity else None
                    except (RuntimeError, TypeError, ValueError):
                        user = None
                event_values = {
                    'request_id': request_id,
                    'user_id': user.user_id if user else None,
                    'user_role': (user.role or 'user') if user else None,
                    'method': request.method,
                    'endpoint': request.endpoint,
                    'path': request.path,
                    'payload_sha256': getattr(
                        g, 'mutation_payload_sha256', hashlib.sha256(b'').hexdigest()
                    ),
                    'response_status': response.status_code,
                    'outcome': 'success' if response.status_code < 400 else 'failed',
                    'ip_address': request.environ.get('HTTP_X_REAL_IP', request.remote_addr),
                    'user_agent': (request.headers.get('User-Agent') or '')[:1000],
                    'created_at': datetime.utcnow(),
                }
                with db.engine.begin() as connection:
                    connection.execute(MutationAudit.__table__.insert().values(**event_values))
                response.headers.setdefault('X-Request-ID', request_id)
            except Exception:
                app.logger.exception('Unable to append mutation audit event')
        return response

    return app

def setup_logging(app):
    if not app.debug:
        if not os.path.exists('logs'):
            os.mkdir('logs')
        file_handler = RotatingFileHandler('logs/app.log', maxBytes=10240, backupCount=10)
        file_handler.setFormatter(logging.Formatter(
            '%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]'
        ))
        file_handler.setLevel(logging.INFO)
        app.logger.addHandler(file_handler)
        app.logger.setLevel(logging.INFO)
        app.logger.info('App startup')

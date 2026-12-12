"""location: what the GeoNames place covers (geonames_scope)

geonames_scope says whether location.geonames_id names the facility itself
('facility'), a site or complex it belongs to ('complex', e.g. a campus), or
the city or area it is in ('locality'). Required by the API whenever a
geonames_id is given (TIB's location spec); nullable here because a location
may have no GeoNames place at all.

Revision ID: f6c8e0a2b4d7
Revises: e5b7d9f1a3c6
Create Date: 2026-12-13 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f6c8e0a2b4d7'
down_revision = 'e5b7d9f1a3c6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('publication_locations', sa.Column('geonames_scope', sa.String(length=20), nullable=True))


def downgrade():
    with op.batch_alter_table('publication_locations') as batch_op:
        batch_op.drop_column('geonames_scope')

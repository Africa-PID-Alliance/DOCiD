"""add publication_locations

Where a DOCiD's physical facility is: facility type, a WGS84 point and/or an
address, web address and public access. At most one row per publication;
required for the "Physical Facility" resource type (enforced in the API, see
app/utils/locations.py), optional for others.

Revision ID: c3e5a7b9d1f4
Revises: d4a6c8e0f2b5
Create Date: 2026-12-09 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c3e5a7b9d1f4'
down_revision = 'd4a6c8e0f2b5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'publication_locations',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('publication_id', sa.Integer(), nullable=False),
        sa.Column('facility_type', sa.String(length=50), nullable=False),
        sa.Column('source_facility_type', sa.String(length=255), nullable=True),
        sa.Column('latitude', sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column('longitude', sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column('street_address', sa.String(length=255), nullable=True),
        sa.Column('locality', sa.String(length=255), nullable=True),
        sa.Column('region', sa.String(length=255), nullable=True),
        sa.Column('postal_code', sa.String(length=32), nullable=True),
        sa.Column('country', sa.String(length=100), nullable=True),
        sa.Column('web_address', sa.String(length=500), nullable=True),
        sa.Column('public_access', sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(['publication_id'], ['publications.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_publication_locations_publication_id'),
        'publication_locations', ['publication_id'], unique=True,
    )


def downgrade():
    op.drop_index(op.f('ix_publication_locations_publication_id'), table_name='publication_locations')
    op.drop_table('publication_locations')

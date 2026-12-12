"""location: one physical_address field and a GeoNames id

publication_locations held the address as five columns (street_address,
locality, region, postal_code, country). They become one free-text
physical_address, e.g. "Harry Thuku Road, Nairobi, Kenya", and the place is
identified by geonames_id (e.g. 184745 = Nairobi, https://sws.geonames.org/184745/).

Any existing address parts are joined into physical_address before the five
columns are dropped. A downgrade restores the columns and puts the whole
physical_address into street_address (it cannot be split back); geonames_id is lost.

Revision ID: e5b7d9f1a3c6
Revises: c3e5a7b9d1f4
Create Date: 2026-12-14 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b7d9f1a3c6'
down_revision = 'c3e5a7b9d1f4'
branch_labels = None
depends_on = None


ADDRESS_PARTS = ('street_address', 'locality', 'region', 'postal_code', 'country')


def upgrade():
    op.add_column('publication_locations', sa.Column('physical_address', sa.String(length=500), nullable=True))
    op.add_column('publication_locations', sa.Column('geonames_id', sa.Integer(), nullable=True))

    # One statement, so it also works in offline (--sql) mode. concat_ws skips
    # NULLs; NULLIF(TRIM(..), '') turns blank parts into NULLs.
    parts = ', '.join(f"NULLIF(TRIM({column}), '')" for column in ADDRESS_PARTS)
    op.execute(
        "UPDATE publication_locations "
        f"SET physical_address = SUBSTR(NULLIF(CONCAT_WS(', ', {parts}), ''), 1, 500)"
    )

    with op.batch_alter_table('publication_locations') as batch_op:
        for column in ADDRESS_PARTS:
            batch_op.drop_column(column)


def downgrade():
    with op.batch_alter_table('publication_locations') as batch_op:
        batch_op.add_column(sa.Column('street_address', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('locality', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('region', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('postal_code', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('country', sa.String(length=100), nullable=True))

    op.execute(
        "UPDATE publication_locations SET street_address = SUBSTR(physical_address, 1, 255) "
        "WHERE physical_address IS NOT NULL"
    )

    with op.batch_alter_table('publication_locations') as batch_op:
        batch_op.drop_column('geonames_id')
        batch_op.drop_column('physical_address')

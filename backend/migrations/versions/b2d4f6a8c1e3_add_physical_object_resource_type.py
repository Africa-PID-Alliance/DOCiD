"""add Physical Object resource type

A new option in the DOCiD form's "Resource Type" dropdown, which lists every
resource_types row.

The Publisher account category's allowlist is deliberately left unchanged, so
restricted Publisher accounts can't mint this type (as with Manuscripts and
Book in f7a9b1c3d5e2).

Inserted by NAME, not id, because environments hold different resource-type
sets (see d5e7b91c2a04). An existing "Physical Object" row is skipped.

Revision ID: b2d4f6a8c1e3
Revises: a1c3e5f7b9d2
Create Date: 2026-12-09 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b2d4f6a8c1e3'
down_revision = 'a1c3e5f7b9d2'
branch_labels = None
depends_on = None


RESOURCE_TYPE_NAME = 'Physical Object'
# Card image already shipped in the frontend bundle (Cultural Heritage uses it too).
POSTER_URL = '/assets/images/museums-Icon.png'

# Every table with a foreign key to resource_types.
REFERENCING_TABLES = (
    'publications',
    'publication_drafts',
    'account_category_resource_types',
    'harvest_source_collections',
)


def upgrade():
    connection = op.get_bind()
    already_present = connection.execute(
        sa.text("SELECT 1 FROM resource_types WHERE resource_type = :name"),
        {'name': RESOURCE_TYPE_NAME},
    ).first()
    if already_present:
        return
    connection.execute(
        sa.text(
            "INSERT INTO resource_types (resource_type, default_poster_url) "
            "VALUES (:name, :poster)"
        ),
        {'name': RESOURCE_TYPE_NAME, 'poster': POSTER_URL},
    )


def downgrade():
    connection = op.get_bind()
    row = connection.execute(
        sa.text("SELECT id FROM resource_types WHERE resource_type = :name"),
        {'name': RESOURCE_TYPE_NAME},
    ).first()
    if row is None:
        return
    # Never strand anything: only remove the type if nothing refers to it.
    in_use = any(
        connection.execute(
            sa.text(f"SELECT 1 FROM {table} WHERE resource_type_id = :id LIMIT 1"),
            {'id': row[0]},
        ).first()
        for table in REFERENCING_TABLES
    )
    if in_use:
        return
    connection.execute(sa.text("DELETE FROM resource_types WHERE id = :id"), {'id': row[0]})

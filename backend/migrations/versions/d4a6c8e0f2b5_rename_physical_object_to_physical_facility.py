"""rename the Physical Object resource type to Physical Facility

b2d4f6a8c1e3 (shipped) added the type as "Physical Object"; it is meant to be
"Physical Facility". The row is renamed in place, so its id, and every
publication, draft or allowlist entry that points at it, stays the same.

Matched by NAME, not id, because environments hold different resource-type
sets (see d5e7b91c2a04). Nothing is renamed when there is no "Physical Object"
row, or when a "Physical Facility" row already exists (two rows would then
share a name).

Revision ID: d4a6c8e0f2b5
Revises: b2d4f6a8c1e3
Create Date: 2026-12-11 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd4a6c8e0f2b5'
down_revision = 'b2d4f6a8c1e3'
branch_labels = None
depends_on = None


OLD_NAME = 'Physical Object'
NEW_NAME = 'Physical Facility'


def _rename(from_name, to_name):
    connection = op.get_bind()
    target_taken = connection.execute(
        sa.text("SELECT 1 FROM resource_types WHERE resource_type = :name"),
        {'name': to_name},
    ).first()
    if target_taken:
        return
    connection.execute(
        sa.text("UPDATE resource_types SET resource_type = :to_name WHERE resource_type = :from_name"),
        {'to_name': to_name, 'from_name': from_name},
    )


def upgrade():
    _rename(OLD_NAME, NEW_NAME)


def downgrade():
    _rename(NEW_NAME, OLD_NAME)

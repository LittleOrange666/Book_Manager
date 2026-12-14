"""Widen users.password for werkzeug hashes (scrypt hashes are ~162 chars).

Also safe on databases where the old ensure_schema() already widened it.

Revision ID: 0002_password_hash_length
Revises: 0001_baseline
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = '0002_password_hash_length'
down_revision = '0001_baseline'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch_op:
        batch_op.alter_column('password', existing_type=sa.String(length=100), type_=sa.String(length=255),
                              existing_nullable=False)


def downgrade():
    with op.batch_alter_table('users') as batch_op:
        batch_op.alter_column('password', existing_type=sa.String(length=255), type_=sa.String(length=100),
                              existing_nullable=False)

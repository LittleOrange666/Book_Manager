"""Baseline: the schema db.create_all() produced before migrations were introduced.

Databases created that way have no alembic_version table; schema.upgrade_database() stamps them
with this revision before upgrading.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = '0001_baseline'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'books',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('uid', sa.String(length=100), nullable=False),
        sa.Column('title', sa.String(length=500), nullable=False),
        sa.Column('dirname', sa.String(length=200), nullable=False),
        sa.Column('completed', sa.Boolean(), nullable=True),
        sa.Column('source', sa.String(length=100), nullable=True),
        sa.Column('torrent_hash', sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uid'),
    )
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('username', sa.String(length=100), nullable=False),
        sa.Column('password', sa.String(length=100), nullable=False),
        sa.Column('is_admin', sa.Boolean(), nullable=True),
        sa.Column('info', sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('username'),
    )
    op.create_table(
        'downloads',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('uid', sa.String(length=100), nullable=False),
        sa.Column('title', sa.String(length=500), nullable=False),
        sa.Column('dirname', sa.String(length=200), nullable=False),
        sa.Column('source', sa.String(length=100), nullable=True),
        sa.Column('auth', sa.String(length=200), nullable=False),
        sa.Column('link', sa.String(length=200), nullable=False),
        sa.Column('wait', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uid'),
    )


def downgrade():
    op.drop_table('downloads')
    op.drop_table('users')
    op.drop_table('books')

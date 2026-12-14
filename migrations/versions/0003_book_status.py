"""Merge Book.completed and the downloads table into books.status / books.ready.

- completed=True  -> ready=True,  status='completed'
- completed=False -> ready=False, status='downloading'
- each downloads row -> its book gets status='queued' plus link/auth/retry_at (from wait)/queued_at;
  a row with no book becomes a new not-ready book. queued_at keeps the old queue order (downloads.id),
  which sorts before any epoch-based queued_at written later.
- a book that was downloading *and* queued loses its torrent hash and dirname, as prepare_download
  does today; the worker then removes that torrent from qBittorrent as untracked.

Revision ID: 0003_book_status
Revises: 0002_password_hash_length
Create Date: 2026-12-14
"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = '0003_book_status'
down_revision = '0002_password_hash_length'
branch_labels = None
depends_on = None

books = sa.table(
    'books',
    sa.column('id', sa.Integer), sa.column('uid', sa.String), sa.column('title', sa.String),
    sa.column('dirname', sa.String), sa.column('completed', sa.Boolean), sa.column('ready', sa.Boolean),
    sa.column('status', sa.String), sa.column('source', sa.String), sa.column('torrent_hash', sa.String),
    sa.column('link', sa.String), sa.column('auth', sa.String), sa.column('queued_at', sa.Integer),
    sa.column('retry_at', sa.Integer),
)
downloads = sa.table(
    'downloads',
    sa.column('id', sa.Integer), sa.column('uid', sa.String), sa.column('title', sa.String),
    sa.column('dirname', sa.String), sa.column('source', sa.String), sa.column('auth', sa.String),
    sa.column('link', sa.String), sa.column('wait', sa.Integer),
)


def upgrade():
    with op.batch_alter_table('books') as batch_op:
        batch_op.add_column(sa.Column('ready', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column('status', sa.String(length=20), nullable=False, server_default='completed'))
        batch_op.add_column(sa.Column('link', sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column('auth', sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column('queued_at', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('retry_at', sa.Integer(), nullable=True))
        batch_op.alter_column('dirname', existing_type=sa.String(length=200), nullable=True)

    bind = op.get_bind()
    bind.execute(books.update().where(books.c.completed == sa.false())
                 .values(ready=False, status='downloading'))

    for d in bind.execute(sa.select(downloads).order_by(downloads.c.id)).mappings().all():
        job = dict(status='queued', link=d['link'], auth=d['auth'], retry_at=d['wait'], queued_at=d['id'])
        book = bind.execute(sa.select(books.c.id, books.c.ready).where(books.c.uid == d['uid'])).mappings().first()
        if book is None:
            bind.execute(books.insert().values(uid=d['uid'], title=d['title'] or '', dirname=None, ready=False,
                                               source=d['source'], **job))
            continue
        if not book['ready']:
            job.update(torrent_hash=None, dirname=None)
        if d['title']:
            job['title'] = d['title']
        if d['source']:
            job['source'] = d['source']
        bind.execute(books.update().where(books.c.id == book['id']).values(**job))

    with op.batch_alter_table('books') as batch_op:
        batch_op.drop_column('completed')
    op.drop_table('downloads')


def downgrade():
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
    with op.batch_alter_table('books') as batch_op:
        batch_op.add_column(sa.Column('completed', sa.Boolean(), nullable=True))

    bind = op.get_bind()
    queued = bind.execute(sa.select(books).where(books.c.status == 'queued')
                          .order_by(books.c.queued_at, books.c.id)).mappings().all()
    for b in queued:
        bind.execute(downloads.insert().values(uid=b['uid'], title=b['title'], dirname=f"{b['uid']}_{uuid.uuid4().hex}",
                                               source=b['source'], auth=b['auth'] or '', link=b['link'] or '',
                                               wait=b['retry_at'] or 0))
    bind.execute(books.delete().where(books.c.ready == sa.false()).where(books.c.status == 'queued'))
    bind.execute(books.update().values(completed=books.c.ready))

    with op.batch_alter_table('books') as batch_op:
        for column in ('retry_at', 'queued_at', 'auth', 'link', 'status', 'ready'):
            batch_op.drop_column(column)
        batch_op.alter_column('dirname', existing_type=sa.String(length=200), nullable=False)

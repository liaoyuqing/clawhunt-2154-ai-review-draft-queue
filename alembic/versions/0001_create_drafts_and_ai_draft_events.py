"""create drafts and ai_draft_events

Revision ID: 0001
Revises:
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'drafts',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('org_id', sa.Uuid(), nullable=True),
        sa.Column('site_id', sa.Uuid(), nullable=True),
        sa.Column('feature_code', sa.String(length=64), nullable=False),
        sa.Column('source_type', sa.String(length=64), nullable=False),
        sa.Column('source_id', sa.String(length=128), nullable=False),
        sa.Column('title', sa.String(length=300), nullable=False),
        sa.Column('ai_content', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('schema_id', sa.String(length=64), nullable=False),
        sa.Column('schema_version', sa.Integer(), nullable=False),
        sa.Column('gw_request_id', sa.String(length=128), nullable=False),
        sa.Column('drafter_id', sa.String(length=128), nullable=False),
        sa.Column('requested_level', sa.String(length=8), nullable=False),
        sa.Column('final_level', sa.String(length=8), nullable=False),
        sa.Column('status', sa.String(length=24), server_default='pending_review', nullable=False),
        sa.Column('level_reason', sa.String(length=64), server_default='auto_effective', nullable=False),
        sa.Column('effective_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('rejected_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expired_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('rejection_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('created_by', sa.String(length=128), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id', name='pk_drafts'),
        sa.UniqueConstraint('gw_request_id', name='uq_drafts_gw_request_id'),
        sa.CheckConstraint(
            "status IN ('pending_review','effective','rejected','expired')",
            name='ck_drafts_status',
        ),
        sa.CheckConstraint("requested_level IN ('L1','L2','L3')", name='ck_drafts_requested_level'),
        sa.CheckConstraint("final_level IN ('L1','L2','L3')", name='ck_drafts_final_level'),
    )
    op.create_index('ix_drafts_status', 'drafts', ['status'], unique=False)
    op.create_index('ix_drafts_source', 'drafts', ['source_type', 'source_id'], unique=False)

    op.create_table(
        'ai_draft_events',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('org_id', sa.Uuid(), nullable=True),
        sa.Column('site_id', sa.Uuid(), nullable=True),
        sa.Column('event_type', sa.String(length=32), nullable=False),
        sa.Column('draft_id', sa.Uuid(), nullable=False),
        sa.Column('feature_code', sa.String(length=64), nullable=False),
        sa.Column('source_type', sa.String(length=64), nullable=False),
        sa.Column('source_id', sa.String(length=128), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('created_by', sa.String(length=128), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('attempt_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('available_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('ai.draft.effective','ai.draft.rejected','ai.draft.expired')",
            name='ck_ai_draft_events_event_type',
        ),
        sa.ForeignKeyConstraint(
            ['draft_id'], ['drafts.id'], name='fk_ai_draft_events_draft_id', ondelete='RESTRICT'
        ),
        sa.PrimaryKeyConstraint('id', name='pk_ai_draft_events'),
    )
    op.create_index(
        'ix_ai_draft_events_pending',
        'ai_draft_events',
        ['available_at'],
        unique=False,
        postgresql_where=sa.text('published_at IS NULL'),
    )
    op.create_index('ix_ai_draft_events_draft', 'ai_draft_events', ['draft_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_ai_draft_events_draft', table_name='ai_draft_events')
    op.drop_index('ix_ai_draft_events_pending', table_name='ai_draft_events')
    op.drop_table('ai_draft_events')
    op.drop_index('ix_drafts_source', table_name='drafts')
    op.drop_index('ix_drafts_status', table_name='drafts')
    op.drop_table('drafts')

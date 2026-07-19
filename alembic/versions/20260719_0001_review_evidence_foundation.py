"""add commit-bound review evidence

Revision ID: 20260719_0001
Revises: 20260705_0001
Create Date: 2026-07-19
"""
from alembic import op
import sqlalchemy as sa


revision = "20260719_0001"
down_revision = "20260705_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_review_evidence_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column(
            "source",
            sa.Enum("DETERMINISTIC", "AI", name="reviewevidencesource"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("external_run_id", sa.String(length=255), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PASSED", "FAILED", "ERROR", name="reviewevidencestatus"),
            nullable=False,
        ),
        sa.Column("config_version", sa.String(length=120), nullable=False),
        sa.Column("report_digest", sa.String(length=64), nullable=False),
        sa.Column("details_url", sa.String(length=500), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["plugin_submission_snapshots.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source",
            "provider",
            "external_run_id",
            name="uq_review_evidence_external_run",
        ),
    )
    op.create_index(
        "ix_plugin_review_evidence_runs_id",
        "plugin_review_evidence_runs",
        ["id"],
    )
    op.create_index(
        "ix_plugin_review_evidence_runs_snapshot_id",
        "plugin_review_evidence_runs",
        ["snapshot_id"],
    )
    op.create_index(
        "ix_plugin_review_evidence_runs_source",
        "plugin_review_evidence_runs",
        ["source"],
    )
    op.create_index(
        "ix_plugin_review_evidence_runs_commit_sha",
        "plugin_review_evidence_runs",
        ["commit_sha"],
    )
    op.create_index(
        "ix_plugin_review_evidence_runs_status",
        "plugin_review_evidence_runs",
        ["status"],
    )

    op.create_table(
        "plugin_review_evidence_findings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("tool", sa.String(length=100), nullable=False),
        sa.Column("rule_id", sa.String(length=160), nullable=True),
        sa.Column(
            "severity",
            sa.Enum(
                "CRITICAL",
                "MAJOR",
                "MINOR",
                "NITPICK",
                name="reviewcommentseverity",
            ),
            nullable=False,
        ),
        sa.Column("target_path", sa.String(length=500), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["plugin_review_evidence_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_plugin_review_evidence_findings_id",
        "plugin_review_evidence_findings",
        ["id"],
    )
    op.create_index(
        "ix_plugin_review_evidence_findings_run_id",
        "plugin_review_evidence_findings",
        ["run_id"],
    )
    op.create_index(
        "ix_plugin_review_evidence_findings_tool",
        "plugin_review_evidence_findings",
        ["tool"],
    )
    op.create_index(
        "ix_plugin_review_evidence_findings_severity",
        "plugin_review_evidence_findings",
        ["severity"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_plugin_review_evidence_findings_severity",
        table_name="plugin_review_evidence_findings",
    )
    op.drop_index(
        "ix_plugin_review_evidence_findings_tool",
        table_name="plugin_review_evidence_findings",
    )
    op.drop_index(
        "ix_plugin_review_evidence_findings_run_id",
        table_name="plugin_review_evidence_findings",
    )
    op.drop_index(
        "ix_plugin_review_evidence_findings_id",
        table_name="plugin_review_evidence_findings",
    )
    op.drop_table("plugin_review_evidence_findings")

    op.drop_index(
        "ix_plugin_review_evidence_runs_status",
        table_name="plugin_review_evidence_runs",
    )
    op.drop_index(
        "ix_plugin_review_evidence_runs_commit_sha",
        table_name="plugin_review_evidence_runs",
    )
    op.drop_index(
        "ix_plugin_review_evidence_runs_source",
        table_name="plugin_review_evidence_runs",
    )
    op.drop_index(
        "ix_plugin_review_evidence_runs_snapshot_id",
        table_name="plugin_review_evidence_runs",
    )
    op.drop_index(
        "ix_plugin_review_evidence_runs_id",
        table_name="plugin_review_evidence_runs",
    )
    op.drop_table("plugin_review_evidence_runs")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        sa.Enum(name="reviewevidencestatus").drop(bind, checkfirst=True)
        sa.Enum(name="reviewevidencesource").drop(bind, checkfirst=True)

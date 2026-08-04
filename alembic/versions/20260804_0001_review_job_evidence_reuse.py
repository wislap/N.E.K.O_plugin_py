"""allow repeated review jobs to reuse immutable evidence

Revision ID: 20260804_0001
Revises: 20260802_0002
"""

import sqlalchemy as sa

from alembic import op

revision = "20260804_0001"
down_revision = "20260802_0002"
branch_labels = None
depends_on = None

NAMING_CONVENTION = {
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}


def _evidence_unique_constraint_name() -> str:
    constraints = sa.inspect(op.get_bind()).get_unique_constraints(
        "plugin_review_jobs"
    )
    for constraint in constraints:
        if constraint.get("column_names") == ["evidence_run_id"]:
            return constraint.get("name") or (
                "uq_plugin_review_jobs_evidence_run_id"
            )
    raise RuntimeError(
        "plugin review job evidence uniqueness constraint is missing"
    )


def upgrade() -> None:
    constraint_name = _evidence_unique_constraint_name()
    with op.batch_alter_table(
        "plugin_review_jobs",
        naming_convention=NAMING_CONVENTION,
    ) as batch_op:
        batch_op.drop_constraint(constraint_name, type_="unique")
    op.create_index(
        "ix_plugin_review_jobs_evidence_run_id",
        "plugin_review_jobs",
        ["evidence_run_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_plugin_review_jobs_evidence_run_id",
        table_name="plugin_review_jobs",
    )
    op.execute(
        sa.text(
            """
            UPDATE plugin_review_jobs
            SET evidence_run_id = NULL
            WHERE evidence_run_id IS NOT NULL
              AND id NOT IN (
                  SELECT MAX(id)
                  FROM plugin_review_jobs
                  WHERE evidence_run_id IS NOT NULL
                  GROUP BY evidence_run_id
              )
            """
        )
    )
    with op.batch_alter_table(
        "plugin_review_jobs",
        naming_convention=NAMING_CONVENTION,
    ) as batch_op:
        batch_op.create_unique_constraint(
            "uq_plugin_review_jobs_evidence_run_id",
            ["evidence_run_id"],
        )

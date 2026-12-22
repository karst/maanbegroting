"""budget plan"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("categories", sa.Column("weekly_budget_cents", sa.Integer(), nullable=True))
    op.add_column(
        "categories",
        sa.Column("has_budget", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute("UPDATE categories SET has_budget = 1 WHERE monthly_budget_cents > 0")
    op.create_table(
        "budget_plan",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("income_cents", sa.Integer(), nullable=True),
        sa.Column("bills_account_id", sa.Integer(), nullable=True),
        sa.Column("emergency_account_id", sa.Integer(), nullable=True),
        sa.Column("emergency_target_cents", sa.Integer(), nullable=True),
        sa.Column("emergency_share", sa.Integer(), nullable=False),
        sa.Column("goals_share", sa.Integer(), nullable=False),
        sa.Column("leisure_share", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["bills_account_id"],
            ["accounts.id"],
            name=op.f("fk_budget_plan_bills_account_id"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["emergency_account_id"],
            ["accounts.id"],
            name=op.f("fk_budget_plan_emergency_account_id"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budget_plan")),
    )
    op.create_table(
        "savings_goals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("target_cents", sa.Integer(), nullable=False),
        sa.Column("target_on", sa.Date(), nullable=True),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("saved_cents", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_savings_goals_account_id"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_savings_goals")),
    )
    op.create_index(op.f("ix_savings_goals_account_id"), "savings_goals", ["account_id"])


def downgrade() -> None:
    op.drop_table("savings_goals")
    op.drop_table("budget_plan")
    op.drop_column("categories", "has_budget")
    op.drop_column("categories", "weekly_budget_cents")

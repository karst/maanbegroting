"""home assistant"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nothing ever wrote to these.
    op.drop_table("ha_energy_snapshots")
    op.drop_table("ha_energy_config")
    op.add_column(
        "ha_links", sa.Column("allowed_users", sa.JSON(), nullable=False, server_default="{}")
    )
    op.add_column("ha_links", sa.Column("origins", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("ha_links", sa.Column("last_seen_at", sa.DateTime(), nullable=True))
    op.create_table(
        "ha_energy_snapshots",
        sa.Column(
            "utility",
            sa.Enum(
                "electricity",
                "gas",
                "water",
                "solar_export",
                name="utility",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("amount", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("utility", "day", name=op.f("pk_ha_energy_snapshots")),
    )
    op.create_table(
        "energy_contracts",
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("electricity_microeur", sa.Integer(), nullable=True),
        sa.Column("return_microeur", sa.Integer(), nullable=True),
        sa.Column("gas_microeur", sa.Integer(), nullable=True),
        sa.Column("water_microeur", sa.Integer(), nullable=True),
        sa.Column("fixed_monthly_cents", sa.Integer(), nullable=False),
        sa.Column("advance_monthly_cents", sa.Integer(), nullable=True),
        sa.Column("pays_actual", sa.Boolean(), nullable=False),
        sa.Column("statement_from", sa.Date(), nullable=True),
        sa.Column("statement_to", sa.Date(), nullable=True),
        sa.Column("statement_cents", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("kind", name=op.f("pk_energy_contracts")),
    )


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")

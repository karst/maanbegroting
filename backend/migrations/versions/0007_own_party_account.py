"""own party account, main account"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Plain ADD COLUMN, so that these tables are not rebuilt.
    for table, column in (("accounts", "parent_account_id"), ("own_parties", "account_id")):
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} INTEGER"
            f" CONSTRAINT fk_{table}_{column}_accounts REFERENCES accounts (id) ON DELETE SET NULL"
        )
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.execute("ALTER TABLE accounts ADD COLUMN stands_alone BOOLEAN DEFAULT 0 NOT NULL")


def downgrade() -> None:
    with op.batch_alter_table("own_parties", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("fk_own_parties_account_id_accounts"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_own_parties_account_id"))
        batch_op.drop_column("account_id")

    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("fk_accounts_parent_account_id_accounts"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_accounts_parent_account_id"))
        batch_op.drop_column("stands_alone")
        batch_op.drop_column("parent_account_id")

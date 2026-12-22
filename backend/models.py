"""Full database schema. Every money column is an INTEGER number of cents.

Sign convention: money leaving an account is negative, money arriving is positive.
"""

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from backend import enums as e


class Cents(TypeDecorator):
    """INTEGER cents. SQLite would silently store 12.5, so refuse non-integers here."""

    impl = Integer
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and type(value) is not int:
            raise TypeError(f"money must be whole cents (int), got {value!r}")
        return value


class UtcDateTime(TypeDecorator):
    """Timezone-aware in Python, stored as UTC (SQLite has no timezone type)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("timestamps need a timezone")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=UTC)


def key_enum(enum_class: type[StrEnum]) -> Enum:
    """Store the enum's value as text, with a CHECK constraint in the database."""
    return Enum(
        enum_class,
        native_enum=False,
        create_constraint=True,
        length=32,
        name=enum_class.__name__.lower(),
        values_callable=lambda members: [member.value for member in members],
    )


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        datetime: UtcDateTime,
        dict[str, Any]: JSON,
        list[str]: JSON,
    }


# --- Auth -------------------------------------------------------------------


class AppState(Base):
    """Single row. `is_initialized` closes the first-run setup."""

    __tablename__ = "app_state"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1, autoincrement=False)
    is_initialized: Mapped[bool] = mapped_column(default=False)
    initialized_at: Mapped[datetime | None]


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    # Encrypted with a key derived from APP_SECRET_KEY, never stored in plain text.
    totp_secret_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    totp_confirmed_at: Mapped[datetime | None]
    # Last accepted TOTP time step, so one code cannot be used twice.
    totp_last_step: Mapped[int | None]
    locale: Mapped[e.Locale] = mapped_column(key_enum(e.Locale), default=e.Locale.NL)
    is_admin: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class RecoveryCode(Base):
    __tablename__ = "recovery_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(255))
    used_at: Mapped[datetime | None]


class AuthSession(Base):
    """Web logins and short-lived Home Assistant iframe tokens. Only hashes are kept."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'ha_iframe') = (ha_link_id IS NOT NULL)", name="iframe_needs_link"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    ha_link_id: Mapped[int | None] = mapped_column(
        ForeignKey("ha_links.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[e.SessionKind] = mapped_column(key_enum(e.SessionKind), default=e.SessionKind.WEB)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]


class LoginAttempt(Base):
    """Backs rate limiting, so a restart does not reset the counter."""

    __tablename__ = "login_attempts"
    __table_args__ = (Index(None, "client_ip", "attempted_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    client_ip: Mapped[str] = mapped_column(String(45))
    attempted_at: Mapped[datetime] = mapped_column(default=utcnow)
    succeeded: Mapped[bool]


# --- Budget structure -------------------------------------------------------


class CategoryGroup(Base):
    __tablename__ = "category_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[e.GroupKind] = mapped_column(key_enum(e.GroupKind))
    sort_order: Mapped[int] = mapped_column(default=0)

    categories: Mapped[list["Category"]] = relationship(
        back_populates="group",
        order_by="(Category.key.is_(None), Category.sort_order, Category.id)",
    )


class Category(Base):
    """Seeded categories have a translatable `key`; user-made ones a `custom_name`."""

    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("key IS NOT NULL OR custom_name IS NOT NULL", name="has_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("category_groups.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), index=True)
    key: Mapped[str | None] = mapped_column(String(64), unique=True)
    custom_name: Mapped[str | None] = mapped_column(String(120))
    # Chosen by the week: then the monthly amount is that times 52 / 12.
    weekly_budget_cents: Mapped[int | None] = mapped_column(Cents)
    monthly_budget_cents: Mapped[int] = mapped_column(Cents, default=0)
    # Zero can be a choice too.
    has_budget: Mapped[bool] = mapped_column(default=False)
    budget_scope: Mapped[e.BudgetScope] = mapped_column(
        key_enum(e.BudgetScope), default=e.BudgetScope.SOLO
    )
    default_essentiality: Mapped[e.Essentiality] = mapped_column(
        key_enum(e.Essentiality), default=e.Essentiality.UNKNOWN
    )
    sort_order: Mapped[int] = mapped_column(default=0)
    is_archived: Mapped[bool] = mapped_column(default=False)

    group: Mapped[CategoryGroup] = relationship(back_populates="categories")


class BudgetPlan(Base):
    """How the user wants to divide what is left. Single row, made on the first choice."""

    __tablename__ = "budget_plan"

    id: Mapped[int] = mapped_column(primary_key=True)
    income_cents: Mapped[int | None] = mapped_column(Cents)  # None: as usual
    # Where the money for yearly and quarterly bills is kept.
    bills_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL")
    )
    emergency_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL")
    )
    emergency_target_cents: Mapped[int | None] = mapped_column(Cents)
    emergency_share: Mapped[int] = mapped_column(default=50)
    goals_share: Mapped[int] = mapped_column(default=30)
    leisure_share: Mapped[int] = mapped_column(default=20)


class SavingsGoal(Base):
    __tablename__ = "savings_goals"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    target_cents: Mapped[int] = mapped_column(Cents)
    target_on: Mapped[date | None]
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), index=True
    )
    # Kept by hand when it has no savings account.
    saved_cents: Mapped[int] = mapped_column(Cents, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- Accounts ---------------------------------------------------------------


class BankApp(Base):
    """The registration at Enable Banking, when it was set up in the app. Single row."""

    __tablename__ = "bank_app"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1, autoincrement=False)
    app_id: Mapped[str] = mapped_column(String(64))
    # Encrypted with a key derived from APP_SECRET_KEY.
    private_key_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class BankConnection(Base):
    """One consent at a bank. It expires, after which the user has to renew it."""

    __tablename__ = "bank_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    bank_name: Mapped[str] = mapped_column(String(120))
    bank_country: Mapped[str] = mapped_column(String(2))
    status: Mapped[e.ConnectionStatus] = mapped_column(
        key_enum(e.ConnectionStatus), default=e.ConnectionStatus.PENDING
    )
    # Identifies the user when the bank sends them back; single use.
    state_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    state_expires_at: Mapped[datetime | None]
    session_id: Mapped[str | None] = mapped_column(String(255))
    consent_expires_at: Mapped[datetime | None]
    last_attempt_at: Mapped[datetime | None]
    last_synced_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    accounts: Mapped[list["Account"]] = relationship(back_populates="bank_connection")


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    account_type: Mapped[e.AccountType] = mapped_column(key_enum(e.AccountType))
    budget_scope: Mapped[e.BudgetScope] = mapped_column(key_enum(e.BudgetScope))
    tracking_mode: Mapped[e.TrackingMode] = mapped_column(key_enum(e.TrackingMode))
    iban: Mapped[str | None] = mapped_column(String(34), unique=True)
    # Texts banks print instead of an IBAN, e.g. a savings account number.
    match_aliases: Mapped[list[str]] = mapped_column(default=list)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")

    bank_connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("bank_connections.id", ondelete="SET NULL"), index=True
    )
    # Stable across consents, unlike `provider_uid`, which each new consent replaces.
    provider_account_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    provider_uid: Mapped[str | None] = mapped_column(String(64))
    last_synced_at: Mapped[datetime | None]
    bank_balance_cents: Mapped[int | None] = mapped_column(Cents)

    opening_balance_cents: Mapped[int] = mapped_column(Cents, default=0)
    # The balance is that of the END of this day; later days are added on top.
    last_reconciled_balance_cents: Mapped[int | None] = mapped_column(Cents)
    last_reconciled_at: Mapped[date | None]
    # Credit cards: set by hand, otherwise read from the statements. 31 is the end of a month.
    card_period_end_day: Mapped[int | None]
    card_charge_day: Mapped[int | None]
    is_archived: Mapped[bool] = mapped_column(default=False)
    # Savings: the main account it hangs under. Not set by hand: where its money comes from.
    parent_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), index=True
    )
    stands_alone: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    bank_connection: Mapped[BankConnection | None] = relationship(back_populates="accounts")


class AccountReconciliation(Base):
    """One "check balance" action. Kept apart from transactions so it never counts as income."""

    __tablename__ = "account_reconciliations"
    __table_args__ = (
        CheckConstraint(
            "diff_cents = actual_balance_cents - expected_balance_cents", name="diff_adds_up"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    reconciled_at: Mapped[date]
    expected_balance_cents: Mapped[int] = mapped_column(Cents)
    actual_balance_cents: Mapped[int] = mapped_column(Cents)
    diff_cents: Mapped[int] = mapped_column(Cents)
    diff_kind: Mapped[e.DiffKind | None] = mapped_column(key_enum(e.DiffKind))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- Transactions -----------------------------------------------------------


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        # Hash of the bank API's reference. NULLs do not collide in SQLite.
        UniqueConstraint("account_id", "external_id"),
        # From CSV. The importer must include an occurrence number in the hash, so two
        # genuinely identical purchases on one day both survive.
        UniqueConstraint("account_id", "import_hash"),
        Index(None, "account_id", "booked_on"),
        Index(None, "booked_on"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    external_id: Mapped[str | None] = mapped_column(String(255))
    import_hash: Mapped[str | None] = mapped_column(String(64))

    booked_on: Mapped[date]
    amount_cents: Mapped[int] = mapped_column(Cents)
    counterparty_name: Mapped[str] = mapped_column(String(255), default="")
    counterparty_iban: Mapped[str | None] = mapped_column(String(34))
    description: Mapped[str] = mapped_column(Text, default="")

    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"), index=True
    )
    subscription_id: Mapped[int | None] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="SET NULL"), index=True
    )
    essentiality: Mapped[e.Essentiality] = mapped_column(
        key_enum(e.Essentiality),
        default=e.Essentiality.UNKNOWN,
        server_default=e.Essentiality.UNKNOWN.value,
    )
    user_note: Mapped[str | None] = mapped_column(Text)
    # The user has looked at it, so it leaves the "check this" inbox for good.
    is_checked: Mapped[bool] = mapped_column(default=False)

    is_internal_transfer: Mapped[bool] = mapped_column(default=False)
    # The own account on the other side. Drives the savings shadow ledger, where
    # that other side has no transactions of its own.
    transfer_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    account: Mapped[Account] = relationship(foreign_keys=[account_id])
    category: Mapped[Category | None] = relationship()
    attachments: Mapped[list["TransactionAttachment"]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan", passive_deletes=True
    )


class TransferLink(Base):
    """A group of transactions shown as one. Rejected links stay, so the matcher
    does not propose again what the user has unlinked."""

    __tablename__ = "transfer_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[e.TransferKind] = mapped_column(key_enum(e.TransferKind))
    status: Mapped[e.LinkStatus] = mapped_column(key_enum(e.LinkStatus))
    origin: Mapped[e.Origin] = mapped_column(key_enum(e.Origin))
    transfer_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    members: Mapped[list["TransferLinkMember"]] = relationship(
        back_populates="link", cascade="all, delete-orphan", passive_deletes=True
    )


class OwnParty(Base):
    """Whether a party is an own account outside the app, as answered by the user."""

    __tablename__ = "own_parties"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(300), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    iban: Mapped[str | None] = mapped_column(String(34))
    is_own: Mapped[bool]
    # Set once it was added to the app. Deleting that account puts it back outside.
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class TransferLinkMember(Base):
    __tablename__ = "transfer_link_members"

    link_id: Mapped[int] = mapped_column(
        ForeignKey("transfer_links.id", ondelete="CASCADE"), primary_key=True
    )
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[e.LinkRole] = mapped_column(key_enum(e.LinkRole))

    link: Mapped[TransferLink] = relationship(back_populates="members")
    transaction: Mapped[Transaction] = relationship()


class CardStatement(Base):
    """A credit card statement that was read. Only the last overview of a period that is
    still running is kept; the purchases themselves are transactions."""

    __tablename__ = "card_statements"
    __table_args__ = (
        CheckConstraint(
            "is_final = (charged_on IS NOT NULL AND charged_cents IS NOT NULL)",
            name="final_has_charge",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    period_start: Mapped[date]
    period_end: Mapped[date]
    is_final: Mapped[bool]
    charged_on: Mapped[date | None]
    charged_cents: Mapped[int | None] = mapped_column(Cents)
    # The charge on the bank account, once it has arrived.
    settlement_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class TransactionAttachment(Base):
    __tablename__ = "transaction_attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), index=True
    )
    doc_type: Mapped[e.DocType] = mapped_column(key_enum(e.DocType))
    # Relative to the uploads folder. NULL when the lines were typed in by hand.
    file_path: Mapped[str | None] = mapped_column(String(255))
    raw_extracted_text: Mapped[str | None] = mapped_column(Text)
    parsed_json: Mapped[dict[str, Any] | None]
    parse_status: Mapped[e.ParseStatus] = mapped_column(
        key_enum(e.ParseStatus), default=e.ParseStatus.PENDING
    )
    reconciled_diff_cents: Mapped[int | None] = mapped_column(Cents)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    transaction: Mapped[Transaction] = relationship(back_populates="attachments")
    items: Mapped[list["AttachmentItem"]] = relationship(
        back_populates="attachment", cascade="all, delete-orphan", passive_deletes=True
    )


class AttachmentItem(Base):
    """A receipt line. What was paid for it is `line_total_cents - discount_cents`."""

    __tablename__ = "attachment_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    attachment_id: Mapped[int] = mapped_column(
        ForeignKey("transaction_attachments.id", ondelete="CASCADE"), index=True
    )
    item_name: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[float] = mapped_column(default=1.0)  # may be a weight in kg
    line_total_cents: Mapped[int] = mapped_column(Cents)
    discount_cents: Mapped[int] = mapped_column(Cents, default=0)
    sub_category: Mapped[e.ReceiptSubCategory | None] = mapped_column(
        key_enum(e.ReceiptSubCategory)
    )

    attachment: Mapped[TransactionAttachment] = relationship(back_populates="items")


# --- Subscriptions and rules ------------------------------------------------


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (CheckConstraint("amount_cents >= 0", name="amount_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    normalized_counterparty: Mapped[str] = mapped_column(String(255), index=True)
    amount_cents: Mapped[int] = mapped_column(Cents)
    previous_amount_cents: Mapped[int | None] = mapped_column(Cents)
    cadence: Mapped[e.Cadence] = mapped_column(key_enum(e.Cadence))
    tag: Mapped[e.SubscriptionTag | None] = mapped_column(key_enum(e.SubscriptionTag))
    review_status: Mapped[e.SubscriptionReview] = mapped_column(
        key_enum(e.SubscriptionReview), default=e.SubscriptionReview.DISCOVERED
    )
    origin: Mapped[e.Origin] = mapped_column(key_enum(e.Origin))
    price_if_reenabled_cents: Mapped[int | None] = mapped_column(Cents)
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"), index=True
    )
    first_seen_on: Mapped[date | None]
    last_seen_on: Mapped[date | None]
    next_expected_on: Mapped[date | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DismissedPrediction(Base):
    """One expected payment the user knows will not happen. Later ones are not affected."""

    __tablename__ = "dismissed_predictions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # "income:<payer>" or "subscription:<id>"
    source: Mapped[str] = mapped_column(String(300), index=True)
    expected_on: Mapped[date] = mapped_column(index=True)
    # Copies, so it can still be shown and restored later.
    name: Mapped[str] = mapped_column(String(255))
    amount_cents: Mapped[int] = mapped_column(Cents)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CategorizationRule(Base):
    """Checked from the lowest `priority` number up; the first match wins."""

    __tablename__ = "categorization_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    priority: Mapped[int] = mapped_column(default=100, index=True)
    match_field: Mapped[e.RuleField] = mapped_column(key_enum(e.RuleField))
    match_type: Mapped[e.RuleMatch] = mapped_column(key_enum(e.RuleMatch))
    pattern: Mapped[str] = mapped_column(String(255))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    essentiality: Mapped[e.Essentiality | None] = mapped_column(key_enum(e.Essentiality))
    is_enabled: Mapped[bool] = mapped_column(default=True)


# --- Home Assistant ---------------------------------------------------------


class HaLink(Base):
    """The connected Home Assistant. It contacts this app, never the other way around."""

    __tablename__ = "ha_links"
    __table_args__ = (UniqueConstraint("ha_base_url", "ha_user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    ha_base_url: Mapped[str] = mapped_column(String(255))
    ha_user_id: Mapped[str] = mapped_column(String(64))
    ha_is_admin: Mapped[bool] = mapped_column(default=False)
    # The administrators that were picked: id -> name.
    allowed_users: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Every address this Home Assistant is opened at; only these may show the app.
    origins: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[e.HaLinkStatus] = mapped_column(
        key_enum(e.HaLinkStatus), default=e.HaLinkStatus.ACTIVE
    )
    link_secret_hash: Mapped[str] = mapped_column(String(255))
    last_seen_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class EnergyUsage(Base):
    """What the meters measured in one day, in kWh or cubic metres."""

    __tablename__ = "ha_energy_snapshots"

    utility: Mapped[e.Utility] = mapped_column(key_enum(e.Utility), primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    amount: Mapped[float]


class EnergyContract(Base):
    """One for energy and one for water. Tariffs are in millionths of a euro per unit,
    because a kWh price such as 0.25347 does not fit in whole cents."""

    __tablename__ = "energy_contracts"

    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    starts_on: Mapped[date]  # the contract year turns on this day
    electricity_microeur: Mapped[int | None]
    return_microeur: Mapped[int | None]
    gas_microeur: Mapped[int | None]
    water_microeur: Mapped[int | None]
    # Below zero when the tax reduction is more than the fixed costs.
    fixed_monthly_cents: Mapped[int] = mapped_column(Cents, default=0)
    advance_monthly_cents: Mapped[int | None] = mapped_column(Cents)
    # Pays each month for what was used, instead of an advance.
    pays_actual: Mapped[bool] = mapped_column(default=False)
    # The last yearly bill, to correct the calculation with.
    statement_from: Mapped[date | None]
    statement_to: Mapped[date | None]
    statement_cents: Mapped[int | None] = mapped_column(Cents)

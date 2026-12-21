"""Language-independent keys stored in the database. The frontend translates them."""

from enum import StrEnum


class Locale(StrEnum):
    NL = "nl"
    EN = "en"


class SessionKind(StrEnum):
    WEB = "web"
    HA_IFRAME = "ha_iframe"


class AccountType(StrEnum):
    PERSONAL = "personal"
    JOINT = "joint"
    SAVINGS = "savings"
    CREDIT_CARD = "credit_card"
    PAYPAL = "paypal"


class BudgetScope(StrEnum):
    SOLO = "solo"
    SHARED = "shared"
    SAVINGS = "savings"


class TrackingMode(StrEnum):
    PSD2 = "psd2"
    SHADOW_LEDGER = "shadow_ledger"
    CSV_ONLY = "csv_only"


class DiffKind(StrEnum):
    INTEREST = "interest"
    ROUNDING = "rounding"
    MISSING_TX = "missing_tx"
    OTHER = "other"


class GroupKind(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    SAVING = "saving"


class Essentiality(StrEnum):
    ESSENTIAL = "essential"
    FLEXIBLE = "flexible"
    DISCRETIONARY = "discretionary"
    UNKNOWN = "unknown"


class DocType(StrEnum):
    RECEIPT = "receipt"
    PAYSLIP = "payslip"
    INVOICE = "invoice"
    OTHER = "other"


class ParseStatus(StrEnum):
    PENDING = "pending"
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"
    FAILED = "failed"


class ReceiptSubCategory(StrEnum):
    FRESH_PRODUCE = "fresh_produce"
    DAIRY = "dairy"
    MEAT_VEG = "meat_veg"
    DRINKS_SNACKS = "drinks_snacks"
    HOUSEHOLD = "household"
    DEPOSIT = "deposit"


class TransferKind(StrEnum):
    OWN_ACCOUNTS = "own_accounts"
    PAYPAL = "paypal"
    CREDIT_CARD = "credit_card"


class LinkStatus(StrEnum):
    SUGGESTED = "suggested"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class LinkRole(StrEnum):
    """`outgoing` and `incoming` are the internal movement itself.
    `covered` is the real spending it paid for, which stays in the budget."""

    OUTGOING = "outgoing"
    INCOMING = "incoming"
    COVERED = "covered"


class Origin(StrEnum):
    IMPORT = "import"
    DETECTED = "detected"
    MANUAL = "manual"


class Cadence(StrEnum):
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class SubscriptionTag(StrEnum):
    MUST_HAVE = "must_have"
    GOOD_TO_HAVE = "good_to_have"
    UNNECESSARY = "unnecessary"
    PAUSED = "paused"


class SubscriptionReview(StrEnum):
    DISCOVERED = "discovered"
    ACCEPTED = "accepted"
    DISMISSED = "dismissed"


class RuleField(StrEnum):
    COUNTERPARTY = "counterparty"
    COUNTERPARTY_IBAN = "counterparty_iban"
    DESCRIPTION = "description"


class RuleMatch(StrEnum):
    EQUALS = "equals"
    CONTAINS = "contains"
    REGEX = "regex"


class HaLinkStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class Utility(StrEnum):
    ELECTRICITY = "electricity"
    GAS = "gas"
    WATER = "water"
    SOLAR_EXPORT = "solar_export"


class ConnectionStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    EXPIRED = "expired"

/** What the API returns. Keys such as essentiality are translated on screen. */

export const ESSENTIALITY = ["essential", "flexible", "discretionary"] as const;
export type Essentiality = (typeof ESSENTIALITY)[number] | "unknown";
export const ACCOUNT_TYPES = ["joint", "personal", "savings", "credit_card", "paypal"] as const;
export type AccountType = (typeof ACCOUNT_TYPES)[number];
export type Scope = "solo" | "shared" | "savings";
export const CADENCES = ["monthly", "quarterly", "yearly"] as const;
export type Cadence = (typeof CADENCES)[number];
export const TAGS = ["must_have", "good_to_have", "unnecessary", "paused"] as const;
export type Tag = (typeof TAGS)[number];
export const SUB_CATEGORIES = [
  "fresh_produce",
  "dairy",
  "meat_veg",
  "drinks_snacks",
  "household",
  "deposit",
] as const;

export interface Status {
  is_initialized: boolean;
  is_authenticated: boolean;
  reset_allowed: boolean;
}

export interface Account {
  id: number;
  name: string;
  account_type: AccountType;
  budget_scope: Scope;
  tracking_mode: "psd2" | "shadow_ledger" | "csv_only";
  iban: string | null;
  match_aliases: string[];
  opening_balance_cents: number;
  last_reconciled_at: string | null;
  bank_connection_id: number | null;
  is_archived: boolean;
  balance_cents: number;
  /** Credit cards: the days its statements show, and those set by hand instead. */
  card_cycle: {
    period_end_day: number;
    charge_day: number;
    has_statements: boolean;
    own_period_end_day: number | null;
    own_charge_day: number | null;
  } | null;
  /** Savings: the account it is shown under, what that would be by itself, and the choice. */
  parent_id: number | null;
  auto_parent_id: number | null;
  parent_account_id: number | null;
  stands_alone: boolean;
}

export interface Transaction {
  id: number;
  account_id: number;
  booked_on: string;
  amount_cents: number;
  counterparty_name: string;
  counterparty_iban: string | null;
  description: string;
  category_id: number | null;
  category_key: string | null;
  category_name: string | null;
  subscription_id: number | null;
  essentiality: Essentiality;
  user_note: string | null;
  is_internal_transfer: boolean;
  transfer_account_id: number | null;
  documents: ("receipt" | "payslip" | "invoice" | "other")[];
  /** The monthly charge of a credit card, whose statement the app can read. */
  is_card_charge: boolean;
}

export interface TransactionPage {
  total: number;
  items: Transaction[];
}

export interface TransferLink {
  id: number;
  kind: "own_accounts" | "paypal" | "credit_card";
  status: "suggested" | "confirmed" | "rejected";
  members: { role: "outgoing" | "incoming" | "covered"; transaction: Transaction }[];
}

export interface Category {
  id: number;
  group_id: number;
  key: string | null;
  custom_name: string | null;
  weekly_budget_cents: number | null;
  monthly_budget_cents: number;
  has_budget: boolean;
  budget_scope: Scope;
  is_archived: boolean;
}

export interface CategoryGroup {
  id: number;
  key: string;
  kind: "income" | "expense" | "saving";
  categories: Category[];
}

export interface BriefingLine {
  category_id: number;
  key: string | null;
  custom_name: string | null;
  budget_cents: number;
  actual_cents: number;
  average_cents: number;
  pace_cents: number;
}

export interface BriefingGroup {
  key: string;
  kind: CategoryGroup["kind"];
  budget_cents: number;
  actual_cents: number;
  average_cents: number;
  categories: BriefingLine[];
}

export interface Briefing {
  period: string;
  groups: BriefingGroup[];
  uncategorized_cents: number;
  net: {
    income_cents: number;
    expense_cents: number;
    result_cents: number;
    result_percent: number | null;
  };
  saved_cents: number;
  /** By the plan; only for this month. */
  saving_target_cents: number | null;
  still_to_save_cents: number | null;
  essentiality: Record<Essentiality, { cents: number; percent: number }>;
  payslip: {
    net_cents: number;
    received_cents: number;
    difference_cents: number;
    budgeted_income_cents: number;
  } | null;
  outlook: Outlook;
  /** What is known better than 12/52 of the month. */
  week: {
    income_cents: number;
    expected_income_cents: number;
    income_by_category: Record<string, number>;
    budget_by_category: Record<string, number>;
    this_week: {
      from: string;
      spent_cents: number;
      by_category: Record<string, number>;
      left_by_category: Record<string, number>;
    } | null;
  };
}

export type DetailsPart =
  | "income_expected"
  | "charges_expected"
  | "spent"
  | "usual"
  | "saved"
  | Essentiality;

/** What one number of the briefing consists of. */
export interface Details {
  total_cents: number;
  items: { name: string; date: string; amount_cents: number; rhythm: string | null; is_late: boolean }[];
  categories: {
    category_id: number | null;
    key: string | null;
    custom_name: string | null;
    cents: number;
    count: number;
  }[];
  /** What the habits still cost this month; `items` has the largest one-offs. */
  usual: {
    months: number;
    days: number;
    days_left: number;
    card_days_left: number;
    has_card: boolean;
    one_offs_monthly_cents: number;
    habits: {
      category_id: number | null;
      key: string | null;
      custom_name: string | null;
      monthly_cents: number;
      cents: number;
      is_capped: boolean;
    }[];
  } | null;
}

export interface Outlook {
  /** Only for the current month. */
  month_end: {
    expected_income_cents: number;
    expected_charges_cents: number;
    usual_spending_cents: number;
    /** Below zero when more came back from savings than went there. */
    saved_cents: number;
    months_used: number;
    result_cents: number;
  } | null;
  /** Signed: money still coming in is positive. */
  expected_by_category: Record<string, number>;
  /** The full months before this one, added up. */
  together: {
    months: number;
    first: string;
    last: string;
    result_cents: number;
    average_cents: number;
  } | null;
  different: { name: string; amount_cents: number; usual_cents: number }[];
  income_from: { name: string; amount_cents: number; transaction_id: number }[];
  /** Set when the bank history starts after the beginning of this month. */
  bank_from: string | null;
  missing_statements: number;
}

export interface TrendMonth {
  period: string;
  income_cents: number;
  expense_cents: number;
}

export interface CalendarDay {
  date: string;
  spent_cents: number;
  expected: { name: string; amount_cents: number }[];
  expected_income: { name: string; amount_cents: number }[];
}

export interface Dashboard {
  today: string;
  /** What is expected to be left when the month ends, or null without past months. */
  month_end_cents: number | null;
  safe_to_spend: {
    income_cents: number;
    received_cents: number;
    expected_income: { name: string; date: string; amount_cents: number }[];
    spent_cents: number;
    upcoming_cents: number;
    saved_cents: number;
    /** Below zero while money for a bill still has to come back from savings. */
    still_to_save_cents: number;
    free_cents: number;
    days_left: number;
    per_day_cents: number;
  };
  radar: {
    price_increases: {
      subscription_id: number;
      name: string;
      previous_amount_cents: number;
      amount_cents: number;
    }[];
    overdue: { subscription_id: number; name: string; expected_on: string }[];
    sinking_funds: {
      subscription_id: number;
      name: string;
      amount_cents: number;
      next_expected_on: string | null;
      monthly_cents: number;
    }[];
  };
  month: CalendarDay[];
}

export interface Inbox {
  transactions: {
    reason: "unusual_amount" | "new_counterparty" | "unlabelled";
    transaction: Transaction;
  }[];
  discovered_subscriptions: number;
  suggested_transfers: number;
}

export interface Subscription {
  id: number;
  name: string;
  amount_cents: number;
  previous_amount_cents: number | null;
  cadence: Cadence;
  tag: Tag | null;
  review_status: "discovered" | "accepted" | "dismissed";
  price_if_reenabled_cents: number | null;
  category_id: number | null;
  last_seen_on: string | null;
  next_expected_on: string | null;
  via_paypal: boolean;
}

export interface BankStatus {
  is_configured: boolean;
  redirect_url: string;
  can_reset: boolean;
  connections: {
    id: number;
    bank_name: string;
    status: "active" | "expired";
    days_left: number | null;
    last_synced_at: string | null;
    last_error: string | null;
    account_ids: number[];
  }[];
}

export interface ReceiptItem {
  item_name: string;
  quantity: number;
  line_total_cents: number;
  discount_cents: number;
  sub_category: (typeof SUB_CATEGORIES)[number] | null;
}

export interface PayslipFields {
  gross_cents: number | null;
  net_cents: number | null;
  period_month: string | null;
  hours_worked: number | null;
  holiday_pay_accrued_cents: number | null;
  reimbursements_cents: number | null;
}

export interface DocumentData {
  id: number;
  doc_type: "receipt" | "payslip";
  parse_status: "pending" | "needs_review" | "confirmed" | "failed";
  has_file: boolean;
  fields: Partial<PayslipFields>;
  items: ReceiptItem[];
  difference_cents: number | null;
}

export interface Jar {
  category_id: number;
  key: string | null;
  custom_name: string | null;
  is_chosen: boolean;
  /** By the month. Only what was chosen by the week has a weekly amount. */
  cents: number;
  weekly_cents: number | null;
  /** Recurring costs in it, which cannot be chosen. */
  fixed_cents: number;
  average_cents: number;
  suggested_cents: number;
  is_lowered: boolean;
  spent_cents: number;
  left_cents: number;
  week: { left_cents: number; until: string } | null;
}

export interface Goal {
  id: number;
  name: string;
  target_cents: number;
  target_on: string | null;
  account_id: number | null;
  saved_cents: number;
  monthly_cents: number;
  /** How much more a month it needs to be ready in time. */
  short_cents: number;
  ready_on: string | null;
}

export interface Move {
  account_id: number | null;
  account_name: string | null;
  planned_cents: number;
  back_cents: number;
  moved_cents: number;
  left_cents: number;
}

export interface Plan {
  is_started: boolean;
  months_used: number;
  income: { cents: number; usual_cents: number; is_own: boolean };
  fixed: {
    cents: number;
    lines: {
      subscription_id: number | null;
      name: string | null;
      category_id: number | null;
      key: string | null;
      custom_name: string | null;
      cents: number;
    }[];
  };
  uncategorized_cents: number;
  bills: {
    account_id: number | null;
    lines: {
      subscription_id: number;
      name: string;
      cadence: Cadence;
      amount_cents: number;
      monthly_cents: number;
      next_on: string | null;
      is_paid: boolean;
    }[];
    steady_cents: number;
    monthly_cents: number;
    catch_up_name: string | null;
    saved_cents: number;
  };
  jars: Jar[];
  left_cents: number;
  shares: { emergency: number; goals: number; leisure: number };
  emergency: {
    account_id: number | null;
    target_cents: number | null;
    suggested_cents: number;
    saved_cents: number;
    monthly_cents: number;
    ready_on: string | null;
  };
  goals: Goal[];
  leisure_cents: number;
  set_aside_cents: number;
  moves: Move[];
}

export interface Prediction {
  kind: "income" | "charge";
  source: string;
  name: string;
  date: string;
  amount_cents: number;
  is_late: boolean;
  account_id: number | null;
  subscription_id: number | null;
  category_id: number | null;
  rhythm: string;
  /** Pays for purchases that already count themselves. */
  is_internal: boolean;
  /** Only a credit card statement can still show whether it happened. */
  awaits_statement: boolean;
}

export interface PredictionList {
  items: Prediction[];
  /** The payments behind each source, newest first. */
  history: Record<string, Transaction[]>;
  dismissed: { id: number; name: string; date: string; amount_cents: number }[];
}

export interface CardMonth {
  settlements: {
    transaction: Transaction;
    period_start: string;
    period_end: string;
    has_statement: boolean;
  }[];
  /** The period that has not been charged yet. */
  current: {
    period_start: string;
    period_end: string;
    charge_on: string;
    seen_until: string | null;
    spent_cents: number;
    purchases: number;
  } | null;
}

export interface CardStatement {
  period_start: string;
  period_end: string;
  is_final: boolean;
  charged_on: string | null;
  spent_cents: number;
  purchases: { date: string; name: string; amount_cents: number }[];
  /** With an earlier statement of the same period. */
  compared: "new" | "same" | "different";
  only_in_file: CardStatement["purchases"];
  only_in_app: CardStatement["purchases"];
  settlement: Transaction | null;
}

/** Own accounts that are not in the app. */
export interface OwnPartyList {
  own: { id: number; name: string; iban: string | null }[];
  suggested: { name: string; in_cents: number; out_cents: number; transaction_id: number }[];
}

export type Utility = "electricity" | "solar_export" | "gas" | "water";

export interface EnergyContract {
  starts_on: string;
  electricity_microeur: number | null;
  return_microeur: number | null;
  gas_microeur: number | null;
  water_microeur: number | null;
  fixed_monthly_cents: number;
  advance_monthly_cents: number | null;
  pays_actual: boolean;
  statement_from: string | null;
  statement_to: string | null;
  statement_cents: number | null;
}

export interface EnergyForecast {
  kind: "energy" | "water";
  is_set: boolean;
  settings: EnergyContract | null;
  year_from: string;
  year_to: string;
  usage: {
    utility: Utility;
    unit: string;
    measured: number;
    expected: number;
    days_measured: number;
  }[];
  /** Days on which the meter cannot have been right. Newest first. */
  skipped: { utility: Utility; unit: string; day: string; amount: number }[];
  /** Meters without a tariff. */
  missing: Utility[];
  is_early: boolean;
  factor: number | null;
  factor_from: "bank" | "statement" | null;
  usual_advance_cents: number | null;
  advance_monthly_cents: number | null;
  advance_year_cents: number | null;
  expected_cents: number | null;
  difference_cents: number | null;
  advised_monthly_cents: number | null;
  status: "buffer" | "on_track" | "risk" | null;
}

export interface EnergyReport {
  meters: Utility[];
  contracts: EnergyForecast[];
}

export interface HomeLink {
  status: "none" | "active" | "revoked";
  users: string[];
  origins: string[];
  last_seen_at: string | null;
}

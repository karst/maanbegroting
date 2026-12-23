import { ChevronRight } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { BudgetAmount, type Budget as Chosen, toBody } from "../components/BudgetAmount";
import { CategorySheet } from "../components/CategorySheet";
import { type NumberPart, NumberSheet } from "../components/NumberSheet";
import { OwnQuestions } from "../components/OwnParties";
import {
  Amount,
  Button,
  Checkbox,
  Chips,
  Loaded,
  MoneyField,
  Note,
  PeriodPicker,
  Sheet,
} from "../components/ui";
import { api, query } from "../lib/api";
import { currentPeriod, formatDay, formatPeriod } from "../lib/dates";
import {
  useApi,
  useCategories,
  useCategoryName,
  useMoney,
  usePercent,
  useSave,
} from "../lib/hooks";
import { PerProvider, PerSwitch, usePer } from "../lib/per";
import {
  type Briefing,
  type BriefingGroup,
  type BriefingLine,
  ESSENTIALITY,
  type Outlook,
  type TrendMonth,
} from "../lib/types";
import { byWeek, trendByWeek } from "../lib/weeks";
import { SpendingHabits } from "./SpendingHabits";

export default function Budget() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "habits" ? "habits" : "month";
  return (
    <PerProvider>
      <div className="grid grid-cols-1 gap-6">
        <Chips
          label={t("habits.view")}
          value={view}
          onChange={(next) => setParams(next === "habits" ? { view: next } : {})}
          options={[
            { value: "month", label: t("habits.month_view") },
            { value: "habits", label: t("habits.title") },
          ]}
        />
        {view === "habits" ? (
          <>
            <h1 className="px-2 text-3xl">{t("habits.title")}</h1>
            <SpendingHabits />
          </>
        ) : (
          <Month />
        )}
      </div>
    </PerProvider>
  );
}

function Month() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const period = params.get("period") ?? currentPeriod();
  const [scope, setScope] = useState<"all" | "shared" | "solo">("all");
  const { isWeek } = usePer();
  const [editing, setEditing] = useState<{ line: BriefingLine; group: BriefingGroup } | null>(null);
  const [adding, setAdding] = useState(false);
  const report = useApi<Briefing>(
    `/briefing${query({ period, scope: scope === "all" ? null : scope })}`,
  );
  return (
    <div className="grid grid-cols-1 gap-6">
      <PeriodPicker period={period} onChange={(next) => setParams({ period: next })} />
      <Chips
        label={t("budget.scope")}
        value={scope}
        onChange={setScope}
        options={[
          { value: "all", label: t("budget.everything") },
          { value: "shared", label: t("budget.shared") },
          { value: "solo", label: t("budget.solo") },
        ]}
      />
      <Loaded query={report}>
        {(report) => {
          const data = isWeek ? byWeek(report) : report;
          const edit = (line: BriefingLine, group: BriefingGroup) => {
            const original = report.groups
              .flatMap((g) => g.categories)
              .find((c) => c.category_id === line.category_id);
            setEditing({ line: original ?? line, group });
          };
          return (
            <>
              <OwnQuestions />
              <Summary report={data} original={report} scope={scope === "all" ? null : scope} />
              <PastMonths outlook={data.outlook} />
              {data.saving_target_cents !== null && <Saved report={data} />}
              {data.groups
                .filter((group) => group.kind !== "saving" || data.saving_target_cents === null)
                .map((group) => (
                  <Group
                    key={group.key}
                    group={group}
                    expected={data.outlook.expected_by_category}
                    thisWeek={isWeek && group.kind === "expense" ? report.week.this_week : null}
                    saved={group.kind === "saving" ? data.saved_cents : 0}
                    onEdit={(line) => edit(line, group)}
                  />
                ))}
            </>
          );
        }}
      </Loaded>
      <div className="flex flex-wrap gap-2">
        <Button look="accent" onClick={() => setParams({ view: "habits" })}>
          {t("budget.propose")}
        </Button>
        <Button look="tonal" onClick={() => setAdding(true)}>
          {t("budget.new_category")}
        </Button>
      </div>
      <Trend period={period} />
      {editing && <LineSheet {...editing} period={period} onClose={() => setEditing(null)} />}
      {adding && <CategorySheet onClose={() => setAdding(false)} />}
    </div>
  );
}

type Scope = "shared" | "solo" | null;

function Summary({
  report,
  original,
  scope,
}: {
  report: Briefing;
  original: Briefing;
  scope: Scope;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const percent = usePercent();
  const { isWeek, context } = usePer();
  const [open, setOpen] = useState<NumberPart | null>(null);
  const { net, payslip } = report;
  const end = report.outlook.month_end;
  const result = end ? end.result_cents : net.result_cents;
  const surplus = result >= 0;
  const thisWeek = isWeek ? report.week.this_week : null;
  const toSave = report.still_to_save_cents ?? 0;

  const labels: Record<string, string> = {
    received: t(end ? "budget.income_so_far" : "budget.income"),
    income_expected: t("budget.income_expected"),
    spent: t(end ? "budget.spending_so_far" : "budget.spending"),
    charges_expected: t("budget.charges_expected"),
    usual: t("budget.usual_spending"),
    saved: t(end && report.saved_cents < 0 ? "safe.from_savings" : "budget.saved"),
  };
  const amounts = (r: Briefing): Record<string, number> => ({
    received: r.net.income_cents,
    income_expected: r.outlook.month_end?.expected_income_cents ?? 0,
    spent: r.net.expense_cents,
    charges_expected: r.outlook.month_end?.expected_charges_cents ?? 0,
    usual: r.outlook.month_end?.usual_spending_cents ?? 0,
    saved: r.saved_cents,
    ...Object.fromEntries(
      Object.entries(r.essentiality).map(([level, part]) => [level, part.cents]),
    ),
  });
  const shown = amounts(report);
  const row = (part: NumberPart, sign = 1) => (
    <NumberRow label={labels[part]!} cents={sign * shown[part]!} onClick={() => setOpen(part)} />
  );
  return (
    <section className="grid grid-cols-1 gap-6 rounded-[36px] bg-surface-1 p-5 md:grid-cols-2 md:gap-10 md:p-8">
      <div>
        <div className="mb-5">
          <PerSwitch />
        </div>
        <h2 className="text-lg text-ink-2">
          {t(
            end
              ? surplus
                ? "budget.end_surplus"
                : "budget.end_deficit"
              : surplus
                ? "budget.surplus"
                : "budget.deficit",
            { context },
          )}
        </h2>
        <p
          className={`amount-hero mt-2 text-[clamp(2.25rem,10vw,3.5rem)] ${surplus ? "text-good" : "text-bad"}`}
        >
          {money(Math.abs(result))}
        </p>
        {!end && net.result_percent !== null && (
          <p className="mt-2 text-ink-2">
            {t("budget.of_income", { percent: percent(Math.abs(net.result_percent)) })}
          </p>
        )}
        {end && result > 0 && toSave > 0 && (
          <p className="mt-2 text-ink-2">{t("budget.to_save", { amount: money(toSave) })}</p>
        )}
        <ul className="mt-4 grid grid-cols-1">
          {row("received")}
          {end && row("income_expected")}
          {row("spent", end ? -1 : 1)}
          {end && row("charges_expected", -1)}
          {end && end.months_used > 0 && row("usual", -1)}
          {report.saved_cents !== 0 && row("saved", end ? -1 : 1)}
        </ul>
        {payslip && !isWeek && (
          <dl className="mt-2 grid grid-cols-1 gap-1.5">
            <Line label={t("budget.payslip_net")} cents={payslip.net_cents} />
            {payslip.difference_cents !== 0 && (
              <Line label={t("budget.payslip_difference")} cents={payslip.difference_cents} warn />
            )}
          </dl>
        )}
        {thisWeek && (
          <p className="mt-3 rounded-[18px] bg-surface-2 px-4 py-3">
            {t("budget.this_week", {
              amount: money(thisWeek.spent_cents),
              date: formatDay(thisWeek.from, i18n.language, true),
            })}
          </p>
        )}
        {isWeek && <p className="mt-3 text-sm text-ink-3">{t("budget.week_explain")}</p>}
        {end && !end.months_used && (
          <p className="mt-3 text-sm text-ink-3">{t("budget.usual_unknown")}</p>
        )}
      </div>
      <Essentials report={report} onOpen={setOpen} />
      {open && (
        <NumberSheet
          part={open}
          title={labels[open] ?? t(`enums.essentiality.${open}`)}
          month={amounts(original)[open]!}
          week={amounts(byWeek(original))[open]!}
          period={report.period}
          scope={scope}
          incomeFrom={report.outlook.income_from}
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}

/** A number that opens what is behind it. */
function NumberRow({
  label,
  cents,
  onClick,
}: {
  label: string;
  cents: number;
  onClick: () => void;
}) {
  return (
    <li>
      <button
        type="button"
        aria-haspopup="dialog"
        onClick={onClick}
        className="-mx-2 flex min-h-11 w-[calc(100%+1rem)] items-center justify-between gap-3 rounded-[14px] px-2 text-left hover:bg-surface-2"
      >
        <span className="text-ink-2">{label}</span>
        <span className="flex shrink-0 items-center gap-1">
          <Amount cents={cents} />
          <ChevronRight size={18} className="text-ink-3" aria-hidden />
        </span>
      </button>
    </li>
  );
}

function Line({ label, cents, warn }: { label: string; cents: number; warn?: boolean }) {
  return (
    <div className={`flex justify-between gap-4 ${warn ? "text-warn" : ""}`}>
      <dt className={warn ? "" : "text-ink-2"}>{label}</dt>
      <dd>
        <Amount cents={cents} />
      </dd>
    </div>
  );
}

const LEVEL_COLOR = {
  essential: "bg-spend",
  flexible: "bg-second",
  discretionary: "bg-income",
  unknown: "bg-line",
};

function Essentials({
  report,
  onOpen,
}: {
  report: Briefing;
  onOpen: (level: (typeof ESSENTIALITY)[number] | "unknown") => void;
}) {
  const { t } = useTranslation();
  const percent = usePercent();
  const levels = [...ESSENTIALITY, "unknown" as const].filter(
    (level) => report.essentiality[level].cents > 0,
  );
  if (!levels.length) return null;
  return (
    <div>
      <h3 className="mb-3 text-lg text-ink-2">{t("budget.what_for")}</h3>
      <div className="flex h-7 gap-[2px]" aria-hidden>
        {levels.map((level) => (
          <div
            key={level}
            onClick={() => onOpen(level)}
            style={{ flexGrow: report.essentiality[level].cents }}
            className={`min-w-1 cursor-pointer rounded-[4px] first:rounded-l-full last:rounded-r-full ${LEVEL_COLOR[level]}`}
          />
        ))}
      </div>
      <ul className="mt-3 grid grid-cols-1">
        {levels.map((level) => (
          <li key={level}>
            <button
              type="button"
              aria-haspopup="dialog"
              onClick={() => onOpen(level)}
              className="-mx-2 flex min-h-11 w-[calc(100%+1rem)] items-center gap-3 rounded-[14px] px-2 text-left hover:bg-surface-2"
            >
              <span className={`size-3 shrink-0 rounded-full ${LEVEL_COLOR[level]}`} aria-hidden />
              <span className="flex-1">{t(`enums.essentiality.${level}`)}</span>
              <span className="amount text-ink-3">
                {percent(Math.round(report.essentiality[level].percent))}
              </span>
              <Amount cents={report.essentiality[level].cents} className="min-w-20 text-right" />
              <ChevronRight size={18} className="-ml-2 shrink-0 text-ink-3" aria-hidden />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** With a plan, that says how much to save instead of the categories. */
function Saved({ report }: { report: Briefing }) {
  const { t } = useTranslation();
  const money = useMoney();
  return (
    <Link
      to="/budget?view=habits"
      className="flex items-center justify-between gap-4 rounded-[24px] bg-surface-1 px-5 py-4 hover:bg-surface-2"
    >
      <span className="font-medium">{t("budget.saved")}</span>
      <span className="amount text-ink-2">
        {t("budget.saved_of", {
          actual: money(report.saved_cents),
          budget: money(report.saving_target_cents ?? 0),
        })}
      </span>
    </Link>
  );
}

/** One month on its own says little, so this shows the full months together, and what made
 *  the chosen month different. */
function PastMonths({ outlook }: { outlook: Outlook }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const { context } = usePer();
  const { together, different } = outlook;
  const month = (period: string) => formatPeriod(period, i18n.language, true);
  return (
    <>
      {outlook.bank_from && (
        <Note tone="warn">
          {t("budget.incomplete", { date: formatDay(outlook.bank_from, i18n.language) })}
        </Note>
      )}
      {outlook.missing_statements > 0 && (
        <Note tone="warn">
          {t("budget.missing_statement", { count: outlook.missing_statements })}
        </Note>
      )}
      {(together && together.months > 1) || different.length ? (
        <section className="grid grid-cols-1 gap-5 rounded-[28px] bg-surface-1 p-5">
          {together && together.months > 1 && (
            <div>
              <h2 className="flex items-baseline justify-between gap-4 text-lg">
                {t("budget.together", {
                  first: month(together.first),
                  last: month(together.last),
                })}
                <Amount
                  cents={together.result_cents}
                  sign={together.result_cents > 0}
                  className={together.result_cents < 0 ? "text-bad" : "text-good"}
                />
              </h2>
              <p className="mt-1 text-ink-2">
                {t(together.average_cents < 0 ? "budget.average_short" : "budget.average_left", {
                  amount: money(Math.abs(together.average_cents)),
                  context,
                })}
              </p>
            </div>
          )}
          {different.length > 0 && (
            <div>
              <h2 className="mb-2 text-lg">{t("budget.different")}</h2>
              <ul className="grid grid-cols-1 gap-2.5">
                {different.map((d) => (
                  <li key={d.name} className="flex items-baseline justify-between gap-4">
                    <span className="min-w-0">
                      <span className="block truncate">{d.name}</span>
                      <span className="block text-sm text-ink-3">
                        {d.usual_cents
                          ? t("budget.usually", { amount: money(d.usual_cents) })
                          : t("budget.usually_not")}
                      </span>
                    </span>
                    <Amount cents={d.amount_cents} sign={d.amount_cents > 0} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      ) : null}
    </>
  );
}

/** Money moved to a savings account has no category, so savings are compared as a group. */
function Group({
  group,
  expected,
  thisWeek,
  saved,
  onEdit,
}: {
  group: BriefingGroup;
  expected: Record<string, number>;
  thisWeek: Briefing["week"]["this_week"];
  saved: number;
  onEdit: (line: BriefingLine) => void;
}) {
  const { t } = useTranslation();
  const money = useMoney();
  const nameOf = useCategoryName();
  const [all, setAll] = useState(false);
  const used = group.categories.filter(
    (c) => c.budget_cents || c.actual_cents || c.average_cents || expected[c.category_id],
  );
  const shown = all ? group.categories : used;
  return (
    <section>
      <div className="mb-2 flex items-baseline justify-between gap-4 px-2">
        <h2 className="text-xl">{t(`category_groups.${group.key}`)}</h2>
        {(group.budget_cents > 0 || group.actual_cents !== 0 || saved !== 0) && (
          <p className="amount text-sm text-ink-2">
            {group.budget_cents > 0
              ? t(group.kind === "saving" ? "budget.saved_of" : "budget.actual_of", {
                  actual: money(group.kind === "saving" ? saved : group.actual_cents, {
                    whole: true,
                  }),
                  budget: money(group.budget_cents, { whole: true }),
                })
              : money(group.kind === "saving" ? saved : group.actual_cents, { whole: true })}
          </p>
        )}
      </div>
      <div className="stack">
        {shown.map((line) => (
          <button
            key={line.category_id}
            type="button"
            onClick={() => onEdit(line)}
            className="grid w-full gap-2 px-5 py-3.5 text-left hover:bg-surface-2"
          >
            <span className="flex items-baseline justify-between gap-4">
              <span className="min-w-0 truncate font-medium">
                {nameOf(line.key, line.custom_name)}
              </span>
              <span className="amount">
                {group.kind === "saving" ? (
                  <span className="font-semibold">{money(line.budget_cents)}</span>
                ) : (
                  <>
                    <span className="font-semibold">{money(line.actual_cents)}</span>
                    {line.budget_cents > 0 && (
                      <span className="text-sm text-ink-3">
                        {" "}
                        / {money(line.budget_cents, { whole: true })}
                      </span>
                    )}
                  </>
                )}
              </span>
            </span>
            {group.kind !== "saving" && (
              <BudgetBar
                line={line}
                income={group.kind === "income"}
                expected={Math.abs(expected[line.category_id] ?? 0)}
              />
            )}
            {thisWeek && <ThisWeek week={thisWeek} id={line.category_id} />}
            {!!expected[line.category_id] && (
              <span className="text-sm text-ink-3">
                {t("budget.still_expected", {
                  amount: money(Math.abs(expected[line.category_id] ?? 0)),
                })}
              </span>
            )}
          </button>
        ))}
        {used.length < group.categories.length && (
          <button
            type="button"
            className="min-h-12 px-5 text-left text-sm font-semibold text-primary hover:bg-surface-2"
            onClick={() => setAll(!all)}
          >
            {all
              ? t("budget.hide_unused")
              : t("budget.show_unused", { count: group.categories.length - used.length })}
          </button>
        )}
      </div>
    </section>
  );
}

/** What really went out since Monday, and with a weekly budget what is left until Sunday. */
function ThisWeek({ week, id }: { week: NonNullable<Briefing["week"]["this_week"]>; id: number }) {
  const { t } = useTranslation();
  const money = useMoney();
  const spent = week.by_category[id] ?? 0;
  const left = week.left_by_category[id];
  if (!spent && left === undefined) return null;
  return (
    <span className="text-sm text-ink-2">
      {t("budget.spent_this_week", { amount: money(spent) })}
      {left !== undefined && (
        <span className={left < 0 ? "text-bad" : "text-good"}>
          {", "}
          {t(left < 0 ? "budget.week_over" : "budget.week_left", { amount: money(Math.abs(left)) })}
        </span>
      )}
    </span>
  );
}

/** Fill: actual, then what is still expected in a lighter shade. Upright line: where you would be on an even pace today. */
function BudgetBar({
  line,
  income,
  expected,
}: {
  line: BriefingLine;
  income: boolean;
  expected: number;
}) {
  const { t } = useTranslation();
  const money = useMoney();
  const { actual_cents: actual, budget_cents: budget, pace_cents: pace } = line;
  if (budget <= 0) return null;
  const over = !income && actual > budget;
  const midMonth = !income && pace > 0 && pace < budget;
  return (
    <span className="block">
      <span className="relative block h-3 rounded-full bg-surface-3" aria-hidden>
        {expected > 0 && (
          <span
            style={{
              width: `${Math.min(100, Math.max(0, ((actual + expected) / budget) * 100))}%`,
            }}
            className={`absolute inset-y-0 left-0 rounded-full opacity-40 ${income ? "bg-income" : "bg-spend"}`}
          />
        )}
        <span
          style={{ width: `${Math.min(100, Math.max(0, (actual / budget) * 100))}%` }}
          className={`absolute inset-y-0 left-0 rounded-full ${over ? "bg-bad" : income ? "bg-income" : "bg-spend"}`}
        />
        {midMonth && (
          <span
            style={{ left: `${(pace / budget) * 100}%` }}
            className="absolute -inset-y-1 w-[3px] rounded-full bg-ink ring-2 ring-surface-1"
          />
        )}
      </span>
      {over && (
        <span className="mt-1.5 block text-sm text-bad">
          {t("budget.over", { amount: money(actual - budget) })}
        </span>
      )}
      {!over && midMonth && actual > pace && (
        <span className="mt-1.5 block text-sm text-warn">{t("budget.ahead_of_pace")}</span>
      )}
    </span>
  );
}

function LineSheet({
  line,
  group,
  period,
  onClose,
}: {
  line: BriefingLine;
  group: BriefingGroup;
  period: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const nameOf = useCategoryName();
  const groups = useCategories();
  const category = groups.data?.flatMap((g) => g.categories).find((c) => c.id === line.category_id);
  if (!category) return null;
  return (
    <Sheet title={nameOf(line.key, line.custom_name)} onClose={onClose}>
      <dl className="mb-6 grid grid-cols-1 gap-1.5">
        <Line
          label={t(
            group.kind === "income" ? "budget.received_this_month" : "budget.spent_this_month",
          )}
          cents={line.actual_cents}
        />
        <Line label={t("budget.average")} cents={line.average_cents} />
      </dl>
      <LineForm
        id={category.id}
        weekly={category.weekly_budget_cents}
        monthly={category.monthly_budget_cents}
        isIncome={group.kind === "income"}
        shared={category.budget_scope === "shared"}
        onClose={onClose}
      />
      <Link
        to={`/transactions${query({ period, category: line.category_id })}`}
        className="morph mt-2 flex min-h-12 items-center justify-center font-semibold text-primary hover:bg-surface-3"
      >
        {t("budget.see_transactions")}
      </Link>
    </Sheet>
  );
}

function LineForm(props: {
  id: number;
  weekly: number | null;
  monthly: number;
  isIncome: boolean;
  shared: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [budget, setBudget] = useState<Chosen>({
    per: props.weekly === null ? "month" : "week",
    cents: props.weekly ?? props.monthly,
  });
  const [shared, setShared] = useState(props.shared);
  const save = useSave(
    async () => {
      await api("/budget", "PUT", {
        budgets: [{ category_id: props.id, ...toBody(budget) }],
      });
      if (shared !== props.shared) {
        await api(`/categories/${props.id}`, "PATCH", { budget_scope: shared ? "shared" : "solo" });
      }
    },
    { done: t("budget.saved_budget"), onDone: props.onClose },
  );
  return (
    <div className="grid grid-cols-1 gap-4">
      {props.isIncome ? (
        <MoneyField
          label={t("budget.per_month")}
          cents={budget.cents}
          onChange={(cents) => setBudget({ per: "month", cents })}
        />
      ) : (
        <BudgetAmount value={budget} onChange={setBudget} />
      )}
      <Checkbox label={t("budget.is_shared")} checked={shared} onChange={setShared} />
      <Button
        disabled={budget.cents === null}
        busy={save.isPending}
        onClick={() => save.mutate(undefined)}
      >
        {t("budget.save_budget")}
      </Button>
    </div>
  );
}

function Trend({ period }: { period: string }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const { isWeek, context } = usePer();
  const trend = useApi<TrendMonth[]>(`/trend${query({ period })}`);
  if (!trend.data?.some((m) => m.income_cents || m.expense_cents)) return null;
  const months = isWeek ? trendByWeek(trend.data) : trend.data;
  const series = [
    {
      key: "income_cents",
      name: t("budget.income"),
      color: "var(--color-income)",
      dot: "bg-income",
    },
    {
      key: "expense_cents",
      name: t("budget.spending"),
      color: "var(--color-spend)",
      dot: "bg-spend",
    },
  ] as const;
  return (
    <section className="rounded-[36px] bg-surface-1 p-5 md:p-8">
      <div className="mb-5 flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="text-xl">{t("budget.trend", { context })}</h2>
        <ul className="flex gap-4 text-sm text-ink-2">
          {series.map((s) => (
            <li key={s.key} className="flex items-center gap-2">
              <span className={`size-3 rounded-full ${s.dot}`} aria-hidden /> {s.name}
            </li>
          ))}
        </ul>
      </div>
      <div className="h-64" aria-hidden>
        <ResponsiveContainer>
          <BarChart
            data={months}
            barGap={2}
            barCategoryGap="28%"
            margin={{ left: 0, right: 0, top: 4 }}
          >
            <CartesianGrid vertical={false} stroke="var(--color-surface-3)" />
            <XAxis
              dataKey="period"
              tickFormatter={(p: string) => formatPeriod(p, i18n.language, true)}
              tick={{ fill: "var(--color-ink-3)", fontSize: 13 }}
              axisLine={false}
              tickLine={false}
            />
            <YAxis
              width={64}
              tickFormatter={(cents: number) => money(cents, { whole: true })}
              tick={{ fill: "var(--color-ink-3)", fontSize: 12 }}
              axisLine={false}
              tickLine={false}
              tickCount={4}
            />
            <Tooltip
              cursor={{ fill: "var(--color-surface-2)" }}
              content={({ active, payload, label }) =>
                active && payload?.length ? (
                  <div className="rounded-[16px] bg-surface-3 px-4 py-3 text-sm">
                    <p className="mb-1 font-semibold first-letter:uppercase">
                      {formatPeriod(String(label), i18n.language)}
                    </p>
                    {payload.map((p) => (
                      <p key={String(p.dataKey)} className="flex justify-between gap-6">
                        <span className="text-ink-2">{p.name}</span>
                        <Amount cents={Number(p.value)} />
                      </p>
                    ))}
                  </div>
                ) : null
              }
            />
            {series.map((s) => (
              <Bar
                key={s.key}
                dataKey={s.key}
                name={s.name}
                fill={s.color}
                radius={[4, 4, 0, 0]}
                maxBarSize={28}
                isAnimationActive={false}
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      <details className="mt-3">
        <summary className="min-h-10 w-fit text-sm font-medium text-primary">
          {t("budget.as_table")}
        </summary>
        <table className="mt-2 w-full max-w-lg text-sm">
          <thead className="text-ink-2">
            <tr>
              <th className="py-1 text-left font-medium">{t("budget.month")}</th>
              {series.map((s) => (
                <th key={s.key} className="py-1 text-right font-medium">
                  {s.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {months.map((m) => (
              <tr key={m.period}>
                <td className="py-1 first-letter:uppercase">
                  {formatPeriod(m.period, i18n.language)}
                </td>
                <td className="text-right">
                  <Amount cents={m.income_cents} />
                </td>
                <td className="text-right">
                  <Amount cents={m.expense_cents} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </section>
  );
}

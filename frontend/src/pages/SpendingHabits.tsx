import { Lock, Pencil, Plus } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { BudgetAmount, type Budget, toBody } from "../components/BudgetAmount";
import { CategorySheet } from "../components/CategorySheet";
import { Drawer } from "../components/Drawer";
import {
  Amount,
  Button,
  Field,
  IconButton,
  Loaded,
  MoneyField,
  Note,
  SelectField,
  Sheet,
} from "../components/ui";
import { api } from "../lib/api";
import { formatDay, formatPeriod } from "../lib/dates";
import { useAccounts, useApi, useCategoryName, useMoney, useSave } from "../lib/hooks";
import { toWeek, wholeEuro } from "../lib/money";
import { PerSwitch, usePer } from "../lib/per";
import type { Goal, Jar, Move, Plan } from "../lib/types";
import { SubscriptionSheet } from "./Subscriptions";

type Open =
  | { kind: "income" | "cost" | "category" | "emergency" | "shares" | "new_goal" }
  | { kind: "jar"; jar: Jar }
  | { kind: "goal"; goal: Goal };

/** From what comes in, step by step, to what is free: fixed costs, jars, savings, leisure. */
export function SpendingHabits() {
  const { t } = useTranslation();
  const query = useApi<Plan>("/plan");
  const [open, setOpen] = useState<Open | null>(null);
  const close = () => setOpen(null);
  return (
    <Loaded query={query}>
      {(plan) => (
        <div className="grid grid-cols-1 gap-8">
          {plan.months_used === 0 && <Note>{t("habits.no_months")}</Note>}
          <Overview plan={plan} onIncome={() => setOpen({ kind: "income" })} />
          <Moves moves={plan.moves} bills={plan.bills} />
          <FixedCosts plan={plan} onAdd={() => setOpen({ kind: "cost" })} />
          <Bills plan={plan} onAdd={() => setOpen({ kind: "cost" })} />
          <Jars
            jars={plan.jars}
            onOpen={(jar) => setOpen({ kind: "jar", jar })}
            onAdd={() => setOpen({ kind: "category" })}
          />
          <Leftover plan={plan} onOpen={setOpen} />
          {open?.kind === "income" && <IncomeSheet plan={plan} onClose={close} />}
          {open?.kind === "cost" && <SubscriptionSheet subscription={null} onClose={close} />}
          {open?.kind === "category" && <CategorySheet onClose={close} />}
          {open?.kind === "jar" && <JarSheet jar={open.jar} onClose={close} />}
          {open?.kind === "emergency" && <EmergencySheet plan={plan} onClose={close} />}
          {open?.kind === "shares" && <SharesSheet plan={plan} onClose={close} />}
          {open?.kind === "new_goal" && <GoalSheet goal={null} onClose={close} />}
          {open?.kind === "goal" && <GoalSheet goal={open.goal} onClose={close} />}
        </div>
      )}
    </Loaded>
  );
}

// --- The whole month in one bar ---

function Overview({ plan, onIncome }: { plan: Plan; onIncome: () => void }) {
  const { t } = useTranslation();
  const money = useMoney();
  const { rate, context } = usePer();
  const short = plan.left_cents < 0;
  const saving = plan.set_aside_cents - plan.bills.monthly_cents;
  const parts = [
    {
      key: "fixed",
      cents: plan.fixed.cents + plan.uncategorized_cents + plan.bills.monthly_cents,
      color: "bg-spend",
    },
    { key: "jars", cents: plan.jars.reduce((sum, j) => sum + j.cents, 0), color: "bg-second" },
    { key: "savings", cents: saving, color: "bg-income" },
    { key: "leisure", cents: plan.leisure_cents, color: "bg-free" },
  ];
  return (
    <section className="rounded-[36px] bg-surface-1 p-5 md:p-8">
      <div className="mb-5">
        <PerSwitch />
      </div>
      <h2 className="text-lg text-ink-2">
        {t(short ? "habits.short" : "habits.left", { context })}
      </h2>
      <p
        className={`amount-hero mt-2 text-[clamp(2.25rem,10vw,3.5rem)] ${short ? "text-bad" : "text-good"}`}
      >
        {money(Math.abs(rate(plan.left_cents)))}
      </p>
      <p className="mt-2 text-ink-2">{t(short ? "habits.short_hint" : "habits.left_hint")}</p>
      <div className="mt-6 flex items-center justify-between gap-3">
        <span>
          {t("habits.income", { context })}
          <span className="block text-sm text-ink-3">
            {t(plan.income.is_own ? "habits.income_own" : "habits.income_usual")}
          </span>
        </span>
        <span className="flex items-center gap-1">
          <Amount cents={rate(plan.income.cents)} className="font-semibold" />
          <IconButton label={t("habits.change_income")} onClick={onIncome}>
            <Pencil size={18} />
          </IconButton>
        </span>
      </div>
      <div className="mt-3 flex h-7 gap-[2px]" aria-hidden>
        {parts
          .filter((p) => p.cents > 0)
          .map((p) => (
            <div
              key={p.key}
              style={{ flexGrow: p.cents }}
              className={`min-w-1 rounded-[4px] first:rounded-l-full last:rounded-r-full ${p.color}`}
            />
          ))}
      </div>
      <ul className="mt-4 grid grid-cols-1 gap-2">
        {parts.map((p) => (
          <li key={p.key} className="flex items-center gap-3">
            <span className={`size-3 rounded-full ${p.color}`} aria-hidden />
            <span className="flex-1">{t(`habits.part.${p.key}`)}</span>
            <Amount cents={rate(p.cents)} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function Moves({ moves, bills }: { moves: Move[]; bills: Plan["bills"] }) {
  const { t } = useTranslation();
  const money = useMoney();
  if (!moves.length) return null;
  const paid = bills.lines.filter((b) => b.is_paid).map((b) => b.name);
  return (
    <section>
      <h2 className="mb-3 px-2 text-xl">{t("habits.this_month")}</h2>
      <ul className="stack">
        {moves.map((m) => {
          const name = m.account_name ?? t("habits.no_account");
          const amount = money(Math.abs(m.left_cents));
          const text =
            m.left_cents > 0
              ? t(m.account_id ? "habits.move_to" : "habits.keep_apart", { amount, name })
              : m.left_cents < 0 && m.back_cents > 0
                ? t("habits.move_back", { amount, name })
                : t("habits.move_done", { name });
          return (
            <li key={m.account_id ?? 0} className="px-5 py-4">
              <p className={`font-medium ${m.left_cents === 0 ? "text-good" : ""}`}>{text}</p>
              <p className="mt-0.5 text-sm text-ink-3">
                {t("habits.move_sum", {
                  planned: money(m.planned_cents),
                  moved: money(m.moved_cents),
                })}
                {m.back_cents > 0 &&
                  ` ${t("habits.move_back_sum", { amount: money(m.back_cents) })}`}
                {m.back_cents > 0 && paid.length > 0 && ` (${paid.join(", ")})`}
              </p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// --- What cannot be chosen ---

function FixedCosts({ plan, onAdd }: { plan: Plan; onAdd: () => void }) {
  const { t } = useTranslation();
  const money = useMoney();
  const nameOf = useCategoryName();
  const { rate } = usePer();
  return (
    <Drawer
      name="habits-fixed"
      title={t("habits.fixed")}
      summary={money(rate(plan.fixed.cents))}
      startsOpen={false}
    >
      <p className="mb-3 px-2 text-ink-2">
        {t("habits.fixed_hint")}{" "}
        <Link to="/subscriptions" className="text-primary underline underline-offset-4">
          {t("habits.fixed_change")}
        </Link>
      </p>
      <ul className="stack">
        {plan.fixed.lines.map((line) => {
          const category = line.category_id ? nameOf(line.key, line.custom_name) : null;
          return (
            <li
              key={`${line.subscription_id}-${line.category_id}`}
              className="flex items-center gap-3 px-5 py-3"
            >
              <Lock size={16} className="shrink-0 text-ink-3" aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="block truncate">{line.name ?? category}</span>
                <span className="block truncate text-sm text-ink-3">
                  {line.name ? category : t("habits.fixed_average")}
                </span>
              </span>
              <Amount cents={rate(line.cents)} />
            </li>
          );
        })}
        {plan.uncategorized_cents > 0 && (
          <li>
            <Link
              to="/transactions"
              className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-surface-2"
            >
              <span>
                {t("habits.uncategorized")}
                <span className="block text-sm text-ink-3">{t("habits.uncategorized_hint")}</span>
              </span>
              <Amount cents={rate(plan.uncategorized_cents)} />
            </Link>
          </li>
        )}
        <li className="flex justify-between gap-3 px-5 py-3 font-semibold">
          <span>{t("habits.together")}</span>
          <Amount cents={rate(plan.fixed.cents + plan.uncategorized_cents)} />
        </li>
      </ul>
      <Button look="tonal" className="mt-3" onClick={onAdd}>
        <Plus size={18} aria-hidden /> {t("habits.add_cost")}
      </Button>
    </Drawer>
  );
}

function Bills({ plan, onAdd }: { plan: Plan; onAdd: () => void }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const { rate, context } = usePer();
  const { bills } = plan;
  const save = usePlanSave();
  return (
    <Drawer
      name="habits-bills"
      title={t("habits.bills")}
      summary={t("habits.a_month", { amount: money(rate(bills.monthly_cents)), context })}
    >
      <p className="mb-3 px-2 text-ink-2">{t("habits.bills_hint")}</p>
      {bills.lines.length > 0 && (
        <>
          <ul className="stack">
            {bills.lines.map((b) => (
              <li
                key={b.subscription_id}
                className="flex items-center justify-between gap-4 px-5 py-3"
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium">{b.name}</span>
                  <span className="block text-sm text-ink-3">
                    {money(b.amount_cents)}{" "}
                    <span className="lowercase">{t(`enums.cadence.${b.cadence}`)}</span>
                    {b.next_on && `, ${formatDay(b.next_on, i18n.language)}`}
                  </span>
                </span>
                <span className="shrink-0 text-right">
                  <Amount cents={rate(b.monthly_cents)} className="font-semibold" />
                  <span className="block text-sm text-ink-3">
                    {t("habits.per_month", { context })}
                  </span>
                </span>
              </li>
            ))}
            <li className="px-5 py-3">
              <p className="flex justify-between gap-3 font-semibold">
                <span>{t("habits.set_aside", { context })}</span>
                <Amount cents={rate(bills.monthly_cents)} />
              </p>
              {bills.catch_up_name && (
                <p className="mt-1 text-sm text-warn">
                  {t("habits.catch_up", {
                    amount: money(rate(bills.monthly_cents - bills.steady_cents)),
                    name: bills.catch_up_name,
                  })}
                </p>
              )}
            </li>
          </ul>
          <div className="mt-4">
            <SavingsSelect
              label={t("habits.bills_account")}
              none={t("common.choose")}
              value={bills.account_id}
              onChange={(id) => save.mutate({ bills_account_id: id })}
            />
            {bills.account_id && (
              <p className="mt-2 px-2 text-sm text-ink-2">
                {t("habits.bills_saved", { amount: money(bills.saved_cents) })}
              </p>
            )}
          </div>
        </>
      )}
      <Button look="tonal" className="mt-3" onClick={onAdd}>
        <Plus size={18} aria-hidden /> {t("habits.add_bill")}
      </Button>
    </Drawer>
  );
}

// --- Jars ---

const isUsed = (jar: Jar) => jar.is_chosen || jar.cents > 0 || jar.spent_cents > 0;

function Jars({
  jars,
  onOpen,
  onAdd,
}: {
  jars: Jar[];
  onOpen: (jar: Jar) => void;
  onAdd: () => void;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const nameOf = useCategoryName();
  const { rate, isWeek, context } = usePer();
  const [all, setAll] = useState(false);
  const used = jars.filter(isUsed);
  const open = used.filter((j) => !j.is_chosen && j.suggested_cents > 0);
  const takeAll = useSave(
    () =>
      api("/budget", "PUT", {
        budgets: open.map((j) => ({
          category_id: j.category_id,
          monthly_budget_cents: j.suggested_cents,
        })),
      }),
    { done: t("habits.all_taken") },
  );
  return (
    <section>
      <h2 className="mb-1 px-2 text-xl">{t("habits.jars")}</h2>
      <p className="mb-3 px-2 text-ink-2">{t("habits.jars_hint")}</p>
      {open.length > 0 && (
        <Button className="mb-3" busy={takeAll.isPending} onClick={() => takeAll.mutate(undefined)}>
          {t("habits.take_all", { count: open.length })}
        </Button>
      )}
      <div className="stack">
        {(all ? jars : used).map((jar) => {
          const over = jar.week ? jar.week.left_cents < 0 : jar.left_cents < 0;
          const left = money(Math.abs(jar.week ? jar.week.left_cents : jar.left_cents));
          return (
            <button
              key={jar.category_id}
              type="button"
              onClick={() => onOpen(jar)}
              className="flex w-full items-center justify-between gap-4 px-5 py-3.5 text-left hover:bg-surface-2"
            >
              <span className="min-w-0">
                <span className="block truncate font-medium">
                  {nameOf(jar.key, jar.custom_name)}
                </span>
                <span className="block text-sm text-ink-3">
                  {jar.is_chosen
                    ? t("habits.average", { amount: money(rate(jar.average_cents)), context })
                    : t(jar.is_lowered ? "habits.suggested_lower" : "habits.suggested", {
                        average: money(rate(jar.average_cents)),
                      })}
                </span>
                {jar.is_chosen && (
                  <span className={`block text-sm ${over ? "text-bad" : "text-good"}`}>
                    {jar.week
                      ? t(over ? "habits.week_over" : "habits.week_left", {
                          amount: left,
                          date: formatDay(jar.week.until, i18n.language, true),
                        })
                      : t(over ? "habits.month_over" : "habits.month_left", { amount: left })}
                  </span>
                )}
              </span>
              <span className="shrink-0 text-right">
                <Amount
                  cents={(isWeek ? jar.weekly_cents : null) ?? rate(jar.cents)}
                  className={jar.is_chosen ? "font-semibold" : "text-ink-2"}
                />
                <span className="block text-sm text-ink-3">
                  {t("habits.per_month", { context })}
                </span>
              </span>
            </button>
          );
        })}
        {used.length < jars.length && (
          <button
            type="button"
            className="min-h-12 px-5 text-left text-sm font-semibold text-primary hover:bg-surface-2"
            onClick={() => setAll(!all)}
          >
            {all
              ? t("budget.hide_unused")
              : t("budget.show_unused", { count: jars.length - used.length })}
          </button>
        )}
      </div>
      <Button look="tonal" className="mt-3" onClick={onAdd}>
        <Plus size={18} aria-hidden /> {t("habits.new_jar")}
      </Button>
    </section>
  );
}

function JarSheet({ jar, onClose }: { jar: Jar; onClose: () => void }) {
  const { t } = useTranslation();
  const money = useMoney();
  const nameOf = useCategoryName();
  const { isWeek } = usePer();
  const byWeek = jar.weekly_cents !== null || (isWeek && !jar.is_chosen);
  const [budget, setBudget] = useState<Budget>({
    per: byWeek ? "week" : "month",
    cents: byWeek ? (jar.weekly_cents ?? wholeEuro(toWeek(jar.cents))) : jar.cents,
  });
  const [version, setVersion] = useState(0);
  const weekly = wholeEuro(toWeek(jar.suggested_cents));
  const save = useSave(
    (body: object) =>
      api("/budget", "PUT", { budgets: [{ category_id: jar.category_id, ...body }] }),
    { done: t("budget.saved_budget"), onDone: onClose },
  );
  const suggestion = budget.per === "week" ? weekly : jar.suggested_cents;
  return (
    <Sheet title={nameOf(jar.key, jar.custom_name)} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <div className="rounded-[20px] bg-surface-3 px-5 py-4">
          <p className="text-ink-2">
            {t("habits.you_spend", {
              month: money(jar.average_cents),
              week: money(toWeek(jar.average_cents)),
            })}
          </p>
          {jar.suggested_cents > 0 && (
            <>
              <p className="mt-2">
                {t(jar.is_lowered ? "habits.advice_lower" : "habits.advice", {
                  month: money(jar.suggested_cents),
                  week: money(weekly),
                })}
              </p>
              <Button
                look="accent"
                small
                className="mt-3"
                onClick={() => {
                  setBudget({ ...budget, cents: suggestion });
                  setVersion(version + 1);
                }}
              >
                {t("habits.use_suggestion")}
              </Button>
            </>
          )}
        </div>
        <BudgetAmount key={version} value={budget} onChange={setBudget} />
        {jar.fixed_cents > 0 && (
          <p className="text-sm text-ink-2">
            {t("habits.includes_fixed", { amount: money(jar.fixed_cents) })}
          </p>
        )}
        <Button
          disabled={budget.cents === null}
          busy={save.isPending}
          onClick={() => save.mutate(toBody(budget))}
        >
          {t("budget.save_budget")}
        </Button>
        {jar.is_chosen && (
          <Button look="text" disabled={save.isPending} onClick={() => save.mutate({})}>
            {t("habits.follow_suggestion")}
          </Button>
        )}
      </div>
    </Sheet>
  );
}

// --- What is left ---

function Leftover({ plan, onOpen }: { plan: Plan; onOpen: (open: Open) => void }) {
  const { t } = useTranslation();
  const money = useMoney();
  const { rate, context } = usePer();
  const { emergency, goals, shares } = plan;
  return (
    <section>
      <div className="mb-3 flex items-center justify-between gap-3 px-2">
        <h2 className="text-xl">{t("habits.divide")}</h2>
        <Button look="text" small onClick={() => onOpen({ kind: "shares" })}>
          {t("habits.change_shares")}
        </Button>
      </div>
      <p className="mb-3 px-2 text-ink-2">{t("habits.divide_hint", shares)}</p>
      <div className="stack">
        <Purpose
          name={t("habits.emergency")}
          monthly={emergency.monthly_cents}
          saved={emergency.saved_cents}
          target={emergency.target_cents}
          readyOn={emergency.ready_on}
          onOpen={() => onOpen({ kind: "emergency" })}
        >
          {!emergency.target_cents && (
            <span className="block text-sm text-primary">{t("habits.emergency_set")}</span>
          )}
          {!!emergency.target_cents && !emergency.account_id && (
            <span className="block text-sm text-warn">{t("habits.emergency_account")}</span>
          )}
        </Purpose>
        {goals.map((goal) => (
          <Purpose
            key={goal.id}
            name={goal.name}
            monthly={goal.monthly_cents}
            saved={goal.saved_cents}
            target={goal.target_cents}
            readyOn={goal.ready_on}
            onOpen={() => onOpen({ kind: "goal", goal })}
          >
            {goal.short_cents > 0 && (
              <span className="block text-sm text-warn">
                {t("habits.goal_short", { amount: money(rate(goal.short_cents)), context })}
              </span>
            )}
          </Purpose>
        ))}
        <div className="flex items-center justify-between gap-4 px-5 py-4">
          <span>
            <span className="block font-medium">{t("habits.part.leisure")}</span>
            <span className="block text-sm text-ink-3">{t("habits.leisure_hint")}</span>
          </span>
          <Amount cents={rate(plan.leisure_cents)} className="font-semibold text-good" />
        </div>
      </div>
      <Button look="tonal" className="mt-3" onClick={() => onOpen({ kind: "new_goal" })}>
        <Plus size={18} aria-hidden /> {t("habits.new_goal")}
      </Button>
    </section>
  );
}

function Purpose(props: {
  name: string;
  monthly: number;
  saved: number;
  target: number | null;
  readyOn: string | null;
  onOpen: () => void;
  children: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const { rate, context } = usePer();
  const { saved, target } = props;
  const isDone = !!target && saved >= target;
  return (
    <button
      type="button"
      onClick={props.onOpen}
      className="grid w-full gap-2 px-5 py-4 text-left hover:bg-surface-2"
    >
      <span className="flex items-baseline justify-between gap-4">
        <span className="min-w-0 truncate font-medium">{props.name}</span>
        <span className="amount shrink-0 font-semibold">
          {t("habits.a_month", { amount: money(rate(props.monthly)), context })}
        </span>
      </span>
      {!!target && (
        <>
          <span className="block h-3 rounded-full bg-surface-3" aria-hidden>
            <span
              style={{ width: `${Math.min(100, (saved / target) * 100)}%` }}
              className="block h-full rounded-full bg-income"
            />
          </span>
          <span className="block text-sm text-ink-3">
            {t("habits.saved_of", { saved: money(saved), target: money(target) })}
            {isDone
              ? `, ${t("habits.reached")}`
              : props.readyOn &&
                `, ${t("habits.ready", { month: formatPeriod(props.readyOn.slice(0, 7), i18n.language) })}`}
          </span>
        </>
      )}
      {props.children}
    </button>
  );
}

// --- Sheets ---

function usePlanSave(onDone?: () => void) {
  const { t } = useTranslation();
  return useSave((body: object) => api("/plan", "PATCH", body), {
    done: t("habits.saved"),
    onDone,
  });
}

function SavingsSelect(props: {
  label: string;
  none: string;
  value: number | null;
  onChange: (id: number | null) => void;
}) {
  const { t } = useTranslation();
  const savings = (useAccounts().data ?? []).filter((a) => a.account_type === "savings");
  return (
    <div>
      <SelectField
        label={props.label}
        value={props.value ?? ""}
        onChange={(e) => props.onChange(Number(e.target.value) || null)}
      >
        <option value="">{props.none}</option>
        {savings.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </SelectField>
      {!savings.length && (
        <p className="mt-1.5 text-sm text-ink-3">{t("habits.no_savings_account")}</p>
      )}
    </div>
  );
}

function IncomeSheet({ plan, onClose }: { plan: Plan; onClose: () => void }) {
  const { t } = useTranslation();
  const money = useMoney();
  const [cents, setCents] = useState<number | null>(plan.income.cents);
  const save = usePlanSave(onClose);
  return (
    <Sheet title={t("habits.income")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <p className="text-ink-2">
          {t("habits.income_explain", { amount: money(plan.income.usual_cents) })}
        </p>
        <MoneyField label={t("habits.income_month")} cents={cents} onChange={setCents} />
        <Button
          disabled={cents === null}
          busy={save.isPending}
          onClick={() => save.mutate({ income_cents: cents })}
        >
          {t("habits.save")}
        </Button>
        {plan.income.is_own && (
          <Button look="text" onClick={() => save.mutate({ income_cents: null })}>
            {t("habits.income_back")}
          </Button>
        )}
      </div>
    </Sheet>
  );
}

function EmergencySheet({ plan, onClose }: { plan: Plan; onClose: () => void }) {
  const { t } = useTranslation();
  const money = useMoney();
  const { emergency } = plan;
  const [target, setTarget] = useState(emergency.target_cents);
  const [account, setAccount] = useState(emergency.account_id);
  const [version, setVersion] = useState(0);
  const save = usePlanSave(onClose);
  return (
    <Sheet title={t("habits.emergency")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <p className="text-ink-2">
          {t("habits.emergency_explain", { amount: money(emergency.suggested_cents) })}
        </p>
        {emergency.suggested_cents > 0 && (
          <Button
            look="accent"
            small
            className="justify-self-start"
            onClick={() => {
              setTarget(emergency.suggested_cents);
              setVersion(version + 1);
            }}
          >
            {t("habits.use_suggestion")}
          </Button>
        )}
        <MoneyField
          key={version}
          label={t("habits.emergency_minimum")}
          cents={target}
          onChange={setTarget}
        />
        <SavingsSelect
          label={t("habits.where")}
          none={t("common.choose")}
          value={account}
          onChange={setAccount}
        />
        <Button
          disabled={target === null}
          busy={save.isPending}
          onClick={() =>
            save.mutate({ emergency_target_cents: target, emergency_account_id: account })
          }
        >
          {t("habits.save")}
        </Button>
      </div>
    </Sheet>
  );
}

function SharesSheet({ plan, onClose }: { plan: Plan; onClose: () => void }) {
  const { t } = useTranslation();
  const [emergency, setEmergency] = useState(String(plan.shares.emergency));
  const [goals, setGoals] = useState(String(plan.shares.goals));
  const save = usePlanSave(onClose);
  const leisure = 100 - Number(emergency) - Number(goals);
  const isValid = [Number(emergency), Number(goals), leisure].every(
    (n) => Number.isInteger(n) && n >= 0 && n <= 100,
  );
  return (
    <Sheet title={t("habits.change_shares")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <p className="text-ink-2">{t("habits.shares_explain")}</p>
        <Field
          label={t("habits.share_emergency")}
          inputMode="numeric"
          value={emergency}
          onChange={(e) => setEmergency(e.target.value)}
        />
        <Field
          label={t("habits.share_goals")}
          inputMode="numeric"
          value={goals}
          onChange={(e) => setGoals(e.target.value)}
        />
        <p className={isValid ? "" : "text-bad"} role="status">
          {isValid ? t("habits.share_leisure", { percent: leisure }) : t("habits.shares_wrong")}
        </p>
        <Button
          disabled={!isValid}
          busy={save.isPending}
          onClick={() =>
            save.mutate({
              emergency_share: Number(emergency),
              goals_share: Number(goals),
              leisure_share: leisure,
            })
          }
        >
          {t("habits.save")}
        </Button>
      </div>
    </Sheet>
  );
}

function GoalSheet({ goal, onClose }: { goal: Goal | null; onClose: () => void }) {
  const { t } = useTranslation();
  const [name, setName] = useState(goal?.name ?? "");
  const [target, setTarget] = useState<number | null>(goal?.target_cents ?? null);
  const [on, setOn] = useState(goal?.target_on ?? "");
  const [account, setAccount] = useState(goal?.account_id ?? null);
  const [saved, setSaved] = useState<number | null>(
    goal && !goal.account_id ? goal.saved_cents : 0,
  );
  const save = useSave(
    () =>
      api(goal ? `/goals/${goal.id}` : "/goals", goal ? "PATCH" : "POST", {
        name: name.trim(),
        target_cents: target,
        target_on: on || null,
        account_id: account,
        saved_cents: account ? 0 : saved,
      }),
    { done: t("habits.goal_saved"), onDone: onClose },
  );
  const remove = useSave(() => api(`/goals/${goal?.id}`, "DELETE"), {
    done: t("habits.goal_removed"),
    onDone: onClose,
  });
  return (
    <Sheet title={goal ? goal.name : t("habits.new_goal")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <Field
          label={t("habits.goal_name")}
          maxLength={120}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <MoneyField label={t("habits.goal_target")} cents={target} onChange={setTarget} />
        <Field
          label={t("habits.goal_date")}
          hint={t("habits.goal_date_hint")}
          type="date"
          value={on}
          onChange={(e) => setOn(e.target.value)}
        />
        <SavingsSelect
          label={t("habits.where")}
          none={t("habits.goal_by_hand")}
          value={account}
          onChange={setAccount}
        />
        {!account && (
          <MoneyField label={t("habits.goal_so_far")} cents={saved} onChange={setSaved} />
        )}
        <Button
          disabled={!name.trim() || !target || saved === null}
          busy={save.isPending}
          onClick={() => save.mutate(undefined)}
        >
          {t("habits.save")}
        </Button>
        {goal && (
          <Button look="text" busy={remove.isPending} onClick={() => remove.mutate(undefined)}>
            {t("habits.goal_remove")}
          </Button>
        )}
      </div>
    </Sheet>
  );
}

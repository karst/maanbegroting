import { AnimatePresence, motion } from "framer-motion";
import { Check, ChevronRight } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { EnergyCard } from "../components/EnergyCard";
import { CardStatements } from "../components/CardStatements";
import { GettingStarted } from "../components/GettingStarted";
import { MonthStrip } from "../components/MonthStrip";
import { OwnQuestions } from "../components/OwnParties";
import { TransactionSheet } from "../components/TransactionSheet";
import { Amount, Button, Loaded } from "../components/ui";
import { api } from "../lib/api";
import { formatDay } from "../lib/dates";
import { useAccounts, useApi, useMoney, useSave } from "../lib/hooks";
import { type Dashboard as Data, ESSENTIALITY, type Inbox, type Transaction } from "../lib/types";

export function Dashboard() {
  const { t } = useTranslation();
  const dashboard = useApi<Data>("/dashboard");
  const accounts = useAccounts();
  if (accounts.data?.length === 0) {
    return (
      <div className="grid grid-cols-1 gap-6">
        <div className="px-2">
          <h1 className="text-3xl">{t("welcome.title")}</h1>
          <p className="mt-2 max-w-prose text-ink-2">{t("welcome.text")}</p>
        </div>
        <GettingStarted />
      </div>
    );
  }
  return (
    <div className="grid grid-cols-1 gap-8">
      <h1 className="sr-only">{t("nav.overview")}</h1>
      <Loaded query={dashboard}>
        {(data) => (
          <>
            <GettingStarted />
            <MonthHero data={data} />
            <CardStatements period={data.today.slice(0, 7)} />
            <OwnQuestions />
            <InboxStack />
            <Radar radar={data.radar} />
            <EnergyCard />
          </>
        )}
      </Loaded>
    </div>
  );
}

function MonthHero({ data }: { data: Data }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const safe = data.safe_to_spend;
  const short = safe.free_cents < 0;
  const expected = safe.expected_income.reduce((sum, e) => sum + e.amount_cents, 0);
  const restOfBudget = safe.income_cents - safe.received_cents - expected;
  const sums = [
    { label: t("safe.received"), cents: safe.received_cents },
    ...safe.expected_income.map((e) => ({
      label: t("safe.expected", { name: e.name, date: formatDay(e.date, i18n.language) }),
      cents: e.amount_cents,
    })),
    ...(restOfBudget > 0 ? [{ label: t("safe.rest_of_budget"), cents: restOfBudget }] : []),
    { label: t("safe.spent"), cents: -safe.spent_cents },
    { label: t("safe.upcoming"), cents: -safe.upcoming_cents },
    ...(safe.saved_cents
      ? [{ label: t(safe.saved_cents > 0 ? "safe.saved" : "safe.from_savings"), cents: -safe.saved_cents }]
      : []),
    {
      label: t(safe.still_to_save_cents < 0 ? "safe.comes_back" : "safe.to_save"),
      cents: -safe.still_to_save_cents,
    },
  ];
  return (
    <section className="rounded-[36px] bg-surface-1 p-5 md:p-8">
      <h2 className="text-lg text-ink-2">{short ? t("safe.short") : t("safe.title")}</h2>
      <p
        className={`amount-hero mt-2 text-[clamp(2.5rem,12vw,4.75rem)] ${short ? "text-bad" : "text-primary"}`}
      >
        {money(Math.abs(safe.free_cents))}
      </p>
      <p className="mt-3 text-ink-2">
        {short
          ? t("safe.short_explain", { count: safe.days_left })
          : t("safe.per_day", { amount: money(safe.per_day_cents), count: safe.days_left })}
      </p>
      {data.month_end_cents !== null && (
        <Link to="/budget" className="mt-3 inline-block text-ink-2 underline underline-offset-4">
          {t(data.month_end_cents < 0 ? "safe.end_short" : "safe.end_left", {
            amount: money(Math.abs(data.month_end_cents)),
          })}
        </Link>
      )}
      <div className="mt-6">
        <MonthStrip
          key={data.today}
          days={data.month}
          today={data.today}
          perDay={safe.per_day_cents}
        />
      </div>
      <details className="group mt-3">
        <summary className="flex min-h-11 w-fit list-none items-center gap-1 font-medium text-primary">
          {t("safe.how")}
          <ChevronRight size={18} className="transition-transform group-open:rotate-90" />
        </summary>
        <dl className="mt-2 grid max-w-md gap-2">
          {sums.map((sum, index) => (
            <div key={index} className="flex justify-between gap-4">
              <dt className="text-ink-2">{sum.label}</dt>
              <dd>
                <Amount cents={sum.cents} />
              </dd>
            </div>
          ))}
          <div className="flex justify-between gap-4 border-t border-line pt-2 font-semibold">
            <dt>{t("safe.left")}</dt>
            <dd>
              <Amount cents={safe.free_cents} />
            </dd>
          </div>
        </dl>
      </details>
    </section>
  );
}

/** A small pile of cards; the front one can be answered with one tap. */
function InboxStack() {
  const { t, i18n } = useTranslation();
  const inbox = useApi<Inbox>("/inbox");
  const [open, setOpen] = useState<Transaction | null>(null);
  const label = useSave(({ id, ...body }: { id: number; essentiality?: string; is_checked?: true }) =>
    api(`/transactions/${id}`, "PATCH", body),
  );
  if (!inbox.data) return null;
  const { transactions, discovered_subscriptions, suggested_transfers } = inbox.data;
  const front = transactions.find((item) => item.transaction.id !== (label.isPending ? label.variables.id : -1));
  if (!front && !discovered_subscriptions && !suggested_transfers) return null;

  return (
    <section>
      <h2 className="mb-3 text-2xl">{t("inbox.title")}</h2>
      {front && (
        <div className="relative mb-6">
          {transactions.length > 1 && (
            <div className="absolute inset-x-4 -bottom-2 h-12 rounded-b-[28px] bg-surface-2" />
          )}
          {transactions.length > 2 && (
            <div className="absolute inset-x-8 -bottom-4 h-12 rounded-b-[28px] bg-surface-1" />
          )}
          <AnimatePresence mode="popLayout" initial={false}>
            <motion.article
              key={front.transaction.id}
              initial={{ y: 14, scale: 0.96, opacity: 0 }}
              animate={{ y: 0, scale: 1, opacity: 1 }}
              exit={{ x: 220, rotate: 5, opacity: 0 }}
              transition={{ type: "spring", stiffness: 380, damping: 32 }}
              className="relative rounded-[28px] bg-primary-box p-5 text-on-primary-box md:p-6"
            >
              <p className="text-sm">
                {t(`inbox.${front.reason}`)}
                {transactions.length > 1 && `, ${t("inbox.more", { count: transactions.length - 1 })}`}
              </p>
              <div className="mt-2 flex items-baseline justify-between gap-4">
                <h3 className="min-w-0 truncate text-xl">
                  {front.transaction.counterparty_name || front.transaction.description}
                </h3>
                <Amount cents={front.transaction.amount_cents} className="text-xl font-semibold" />
              </div>
              <p className="text-sm">{formatDay(front.transaction.booked_on, i18n.language)}</p>
              <div className="mt-5 flex flex-wrap gap-2">
                {ESSENTIALITY.map((level) => (
                  <Button
                    key={level}
                    small
                    onClick={() => label.mutate({ id: front.transaction.id, essentiality: level })}
                  >
                    {t(`enums.essentiality.${level}`)}
                  </Button>
                ))}
              </div>
              <div className="mt-2 -ml-3 flex flex-wrap">
                <Button look="text" small className="hover:bg-[#833050]" onClick={() => setOpen(front.transaction)}>
                  {t("inbox.add_details")}
                </Button>
                <Button
                  look="text"
                  small
                  className="hover:bg-[#833050]"
                  onClick={() => label.mutate({ id: front.transaction.id, is_checked: true })}
                >
                  <Check size={16} /> {t("inbox.fine")}
                </Button>
              </div>
            </motion.article>
          </AnimatePresence>
        </div>
      )}
      {(discovered_subscriptions > 0 || suggested_transfers > 0) && (
        <div className="stack">
          {discovered_subscriptions > 0 && (
            <RowLink to="/subscriptions">
              {t("inbox.subscriptions", { count: discovered_subscriptions })}
            </RowLink>
          )}
          {suggested_transfers > 0 && (
            <RowLink to="/transactions">{t("inbox.transfers", { count: suggested_transfers })}</RowLink>
          )}
        </div>
      )}
      {open && <TransactionSheet transaction={open} onClose={() => setOpen(null)} />}
    </section>
  );
}

function RowLink({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <Link to={to} className="flex min-h-14 items-center justify-between gap-4 px-5 py-3 hover:bg-surface-2">
      <span>{children}</span>
      <ChevronRight size={20} className="shrink-0 text-ink-3" aria-hidden />
    </Link>
  );
}

function Radar({ radar }: { radar: Data["radar"] }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  if (!radar.price_increases.length && !radar.overdue.length) return null;
  return (
    <section>
      <h2 className="mb-3 text-2xl">{t("radar.title")}</h2>
      <ul className="stack">
        {radar.price_increases.map((item) => (
          <li key={`price-${item.subscription_id}`} className="px-5 py-4">
            <p className="font-medium">{t("radar.price", { name: item.name })}</p>
            <p className="amount text-sm text-ink-2">
              {t("radar.price_detail", {
                old: money(item.previous_amount_cents),
                new: money(item.amount_cents),
              })}
            </p>
          </li>
        ))}
        {radar.overdue.map((item) => (
          <li key={`late-${item.subscription_id}`} className="px-5 py-4">
            <p className="font-medium">{t("radar.overdue", { name: item.name })}</p>
            <p className="text-sm text-ink-2">
              {t("radar.overdue_detail", { date: formatDay(item.expected_on, i18n.language) })}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

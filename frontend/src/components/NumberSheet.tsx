import { ChevronRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { query } from "../lib/api";
import { formatDay, formatPeriod } from "../lib/dates";
import { useApi, useCategoryName, useMoney } from "../lib/hooks";
import { usePer } from "../lib/per";
import type { Details, DetailsPart, Outlook } from "../lib/types";
import { IncomeFrom } from "./OwnParties";
import { Amount, Loaded, Sheet } from "./ui";

export type NumberPart = DetailsPart | "received";

/** What is behind one number of the budget page. Payments keep their real amounts, also
 *  when the page counts by the week. */
export function NumberSheet(props: {
  part: NumberPart;
  title: string;
  month: number;
  week: number;
  period: string;
  scope: "shared" | "solo" | null;
  incomeFrom: Outlook["income_from"];
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const { isWeek, context } = usePer();
  const { part, period, scope } = props;
  return (
    <Sheet title={props.title} onClose={props.onClose}>
      <p className="amount text-3xl font-semibold">{money(isWeek ? props.week : props.month)}</p>
      <p className="mt-1 mb-5 text-ink-2">
        {t("number.in_month", {
          month: formatPeriod(period, i18n.language),
          amount: money(isWeek ? props.month : props.week),
          context,
        })}
      </p>
      {part === "received" ? (
        <>
          <p className="mb-3 text-ink-2">{t("own.who_paid_hint")}</p>
          <IncomeFrom parties={props.incomeFrom} />
        </>
      ) : (
        <FromServer part={part} period={period} scope={scope} />
      )}
    </Sheet>
  );
}

function FromServer({
  part,
  period,
  scope,
}: {
  part: DetailsPart;
  period: string;
  scope: "shared" | "solo" | null;
}) {
  const { t } = useTranslation();
  const details = useApi<Details>(`/briefing/details${query({ period, part, scope })}`);
  const isExpected = part === "income_expected" || part === "charges_expected";
  const isSpending = !isExpected && part !== "saved" && part !== "usual";
  return (
    <Loaded query={details}>
      {(data) => (
        <div className="grid grid-cols-1 gap-6">
          {!isSpending && <p className="text-ink-2">{t(`number.explain.${part}`)}</p>}
          {part === "usual" && <Usual parts={data.usual} />}
          <Categories lines={data.categories} period={part === "usual" ? null : period} />
          <Items
            items={data.items}
            isExpected={isExpected}
            title={isSpending ? t("number.largest") : null}
          />
          {isExpected && (
            <Link
              to={`/transactions${query({ period })}`}
              className="morph flex min-h-12 items-center justify-center font-semibold text-primary hover:bg-surface-3"
            >
              {t("number.change_expected")}
            </Link>
          )}
        </div>
      )}
    </Loaded>
  );
}

const ROW = "flex min-h-14 items-center justify-between gap-4 bg-surface-3! px-4 py-2.5";

function Categories({ lines, period }: { lines: Details["categories"]; period: string | null }) {
  const { t } = useTranslation();
  const nameOf = useCategoryName();
  const { rate, context } = usePer();
  if (!lines.length) return null;
  return (
    <section>
      <h3 className="mb-2 text-lg">
        {t(period ? "number.by_category" : "number.usual_category", { context })}
      </h3>
      <ul className="stack">
        {lines.map((line) => {
          const name = (
            <span className="min-w-0">
              <span className="block truncate">{nameOf(line.key, line.custom_name)}</span>
              {period && (
                <span className="block text-sm text-ink-3">
                  {t("number.payments", { count: line.count })}
                </span>
              )}
            </span>
          );
          const amount = <Amount cents={rate(line.cents)} />;
          return (
            <li key={line.category_id ?? 0} className="bg-transparent!">
              {period && line.category_id ? (
                <Link
                  to={`/transactions${query({ period, category: line.category_id })}`}
                  className={`${ROW} rounded-[inherit] hover:bg-line!`}
                >
                  {name}
                  <span className="flex items-center gap-1">
                    {amount}
                    <ChevronRight size={18} className="text-ink-3" aria-hidden />
                  </span>
                </Link>
              ) : (
                <div className={`${ROW} rounded-[inherit]`}>
                  {name}
                  {amount}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Items(props: { items: Details["items"]; isExpected: boolean; title: string | null }) {
  const { t, i18n } = useTranslation();
  if (!props.items.length) return null;
  return (
    <section>
      {props.title && <h3 className="mb-2 text-lg">{props.title}</h3>}
      <ul className="stack">
        {props.items.map((item, index) => {
          const date = formatDay(item.date, i18n.language);
          return (
            <li key={`${item.name} ${item.date} ${index}`} className={ROW}>
              <span className="min-w-0">
                <span className="block truncate">{item.name}</span>
                <span className={`block text-sm ${item.is_late ? "text-warn" : "text-ink-3"}`}>
                  {props.isExpected
                    ? t(item.is_late ? "predictions.late" : "predictions.expected", { date })
                    : date}
                </span>
              </span>
              <Amount cents={item.amount_cents} />
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Usual({ parts }: { parts: Details["usual"] }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  return parts.map((part) => {
    const highest = Math.max(...part.months.map((m) => m.cents), 1);
    return (
      <section key={String(part.is_card)}>
        {parts.length > 1 && (
          <h3 className="mb-2 text-lg">
            {t(part.is_card ? "number.usual_card" : "number.usual_bank")}
          </h3>
        )}
        <ul className="grid grid-cols-1 gap-2.5">
          {part.months.map((m) => (
            <li
              key={m.period}
              className="grid grid-cols-[3.5rem_1fr_auto] items-center gap-3 text-sm"
            >
              <span className="text-ink-2 first-letter:uppercase">
                {formatPeriod(m.period, i18n.language, true)}
              </span>
              <span className="h-3 rounded-full bg-surface-3" aria-hidden>
                <span
                  style={{ width: `${(m.cents / highest) * 100}%` }}
                  className="block h-full rounded-full bg-spend"
                />
              </span>
              <Amount cents={m.cents} />
            </li>
          ))}
        </ul>
        <p className="mt-3">
          {t("number.usual_sum", {
            middle: money(part.middle_cents),
            left: part.days_left,
            days: part.days,
            amount: money(part.cents),
          })}
        </p>
      </section>
    );
  });
}

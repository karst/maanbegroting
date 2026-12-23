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
  const money = useMoney();
  const details = useApi<Details>(`/briefing/details${query({ period, part, scope })}`);
  const isExpected = part === "income_expected" || part === "charges_expected";
  const isSpending = !isExpected && part !== "saved" && part !== "usual";
  return (
    <Loaded query={details}>
      {(data) => (
        <div className="grid grid-cols-1 gap-6">
          {!isSpending && <p className="text-ink-2">{t(`number.explain.${part}`)}</p>}
          {part === "usual" && data.usual && <Usual usual={data.usual} />}
          <Categories lines={data.categories} period={period} />
          {part === "usual" && data.usual && data.items.length > 0 && (
            <div>
              <h3 className="mb-1 text-lg">{t("number.one_offs")}</h3>
              <p className="text-ink-2">
                {t("number.one_offs_explain", { amount: money(data.usual.one_offs_monthly_cents) })}
              </p>
            </div>
          )}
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

function Categories({ lines, period }: { lines: Details["categories"]; period: string }) {
  const { t } = useTranslation();
  const nameOf = useCategoryName();
  const { rate, context } = usePer();
  if (!lines.length) return null;
  return (
    <section>
      <h3 className="mb-2 text-lg">{t("number.by_category", { context })}</h3>
      <ul className="stack">
        {lines.map((line) => {
          const name = (
            <span className="min-w-0">
              <span className="block truncate">{nameOf(line.key, line.custom_name)}</span>
              <span className="block text-sm text-ink-3">
                {t("number.payments", { count: line.count })}
              </span>
            </span>
          );
          const amount = <Amount cents={rate(line.cents)} />;
          return (
            <li key={line.category_id ?? 0} className="bg-transparent!">
              {line.category_id ? (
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

/** The habits with what they still cost, and what was left out of them. */
function Usual({ usual }: { usual: NonNullable<Details["usual"]> }) {
  const { t } = useTranslation();
  const money = useMoney();
  const nameOf = useCategoryName();
  const { rate, context } = usePer();
  return (
    <section>
      <ul className="stack">
        {usual.habits.map((h) => (
          <li key={h.category_id ?? 0} className={ROW}>
            <span className="min-w-0">
              <span className="block truncate">{nameOf(h.key, h.custom_name)}</span>
              <span className="block text-sm text-ink-3">
                {t("number.habit_usual", { amount: money(rate(h.monthly_cents)), context })}
                {h.is_capped && `, ${t("number.habit_jar")}`}
              </span>
            </span>
            <span className="shrink-0 text-right">
              <Amount cents={h.cents} />
              <span className="block text-sm text-ink-3">{t("number.habit_left")}</span>
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-sm text-ink-2">
        {t("number.days_left", { left: usual.days_left, days: usual.days })}
        {usual.has_card &&
          usual.card_days_left > usual.days_left &&
          ` ${t("number.card_days_left", { left: usual.card_days_left })}`}
      </p>
    </section>
  );
}

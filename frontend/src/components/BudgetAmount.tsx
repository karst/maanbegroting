import { useTranslation } from "react-i18next";
import { useMoney } from "../lib/hooks";
import { toMonth, toWeek } from "../lib/money";
import { Chips, MoneyField } from "./ui";

export interface Budget {
  per: "week" | "month";
  cents: number | null;
}

export const toBody = ({ per, cents }: Budget) =>
  per === "week" ? { weekly_budget_cents: cents } : { monthly_budget_cents: cents };

/** An amount by the week or by the month; switching converts it. */
export function BudgetAmount({
  value,
  onChange,
}: {
  value: Budget;
  onChange: (value: Budget) => void;
}) {
  const { t } = useTranslation();
  const money = useMoney();
  const { per, cents } = value;
  const convert = per === "week" ? toMonth : toWeek;
  const other = cents === null ? null : convert(cents);
  return (
    <div className="grid grid-cols-1 gap-4">
      <Chips
        label={t("habits.how_often")}
        value={per}
        onChange={(next) => next !== per && onChange({ per: next, cents: other })}
        options={[
          { value: "week", label: t("habits.by_week") },
          { value: "month", label: t("habits.by_month") },
        ]}
      />
      <MoneyField
        key={per}
        label={t(per === "week" ? "habits.budget_week" : "budget.per_month")}
        hint={
          other === null
            ? undefined
            : t(per === "week" ? "habits.is_month" : "habits.is_week", { amount: money(other) })
        }
        cents={cents}
        onChange={(next) => onChange({ per, cents: next })}
      />
    </div>
  );
}

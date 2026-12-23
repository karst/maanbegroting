import { toWeek } from "./money";
import type { Briefing, Essentiality, TrendMonth } from "./types";

/** The same report by the week. Mostly 12/52 of the month; wages that come every few weeks
 *  and weekly budgets are known exactly. */
export function byWeek(report: Briefing): Briefing {
  const { week, net, outlook } = report;
  const end = outlook.month_end;
  const expense = toWeek(net.expense_cents);
  const groups = report.groups.map((group) => {
    const categories = group.categories.map((line) => ({
      ...line,
      budget_cents: week.budget_by_category[line.category_id] ?? toWeek(line.budget_cents),
      actual_cents:
        (group.kind === "income" ? week.income_by_category[line.category_id] : undefined) ??
        toWeek(line.actual_cents),
      average_cents: toWeek(line.average_cents),
      pace_cents: toWeek(line.pace_cents),
    }));
    const sum = (key: "budget_cents" | "actual_cents" | "average_cents") =>
      categories.reduce((total, line) => total + line[key], 0);
    return {
      ...group,
      categories,
      budget_cents: sum("budget_cents"),
      actual_cents: sum("actual_cents"),
      average_cents: sum("average_cents"),
    };
  });
  const charges = toWeek(end?.expected_charges_cents ?? 0);
  const usual = toWeek(end?.usual_spending_cents ?? 0);
  const saved = toWeek(end?.saved_cents ?? 0);
  return {
    ...report,
    groups,
    net: {
      ...net,
      income_cents: week.income_cents,
      expense_cents: expense,
      result_cents: week.income_cents - expense,
    },
    saved_cents: toWeek(report.saved_cents),
    saving_target_cents:
      report.saving_target_cents === null ? null : toWeek(report.saving_target_cents),
    still_to_save_cents: toWeek(report.still_to_save_cents ?? 0),
    essentiality: Object.fromEntries(
      Object.entries(report.essentiality).map(([level, part]) => [
        level,
        { ...part, cents: toWeek(part.cents) },
      ]),
    ) as Record<Essentiality, { cents: number; percent: number }>,
    outlook: {
      ...outlook,
      month_end: end && {
        ...end,
        expected_income_cents: week.expected_income_cents,
        expected_charges_cents: charges,
        usual_spending_cents: usual,
        saved_cents: saved,
        result_cents:
          week.income_cents + week.expected_income_cents - expense - charges - usual - saved,
      },
      expected_by_category: Object.fromEntries(
        Object.entries(outlook.expected_by_category).map(([id, cents]) => [id, toWeek(cents)]),
      ),
      together: outlook.together && {
        ...outlook.together,
        average_cents: toWeek(outlook.together.average_cents),
      },
    },
  };
}

export const trendByWeek = (months: TrendMonth[]): TrendMonth[] =>
  months.map((m) => ({
    ...m,
    income_cents: toWeek(m.income_cents),
    expense_cents: toWeek(m.expense_cents),
  }));

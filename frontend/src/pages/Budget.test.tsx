import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import type { Briefing } from "../lib/types";
import { byWeek } from "../lib/weeks";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import Budget from "./Budget";

const none = { cents: 0, percent: 0 };
const report: Briefing = {
  period: "2026-03",
  groups: [
    {
      key: "income",
      kind: "income",
      budget_cents: 0,
      actual_cents: 200000,
      average_cents: 0,
      categories: [
        {
          category_id: 1,
          key: "salary",
          custom_name: null,
          budget_cents: 0,
          actual_cents: 200000,
          average_cents: 0,
          pace_cents: 0,
        },
      ],
    },
    {
      key: "household",
      kind: "expense",
      budget_cents: 30333,
      actual_cents: 26000,
      average_cents: 26000,
      categories: [
        {
          category_id: 5,
          key: "groceries",
          custom_name: null,
          budget_cents: 30333,
          actual_cents: 26000,
          average_cents: 26000,
          pace_cents: 15000,
        },
      ],
    },
  ],
  uncategorized_cents: 0,
  net: { income_cents: 200000, expense_cents: 26000, result_cents: 174000, result_percent: 87 },
  saved_cents: 13000,
  saving_target_cents: null,
  essentiality: {
    essential: { cents: 26000, percent: 100 },
    flexible: none,
    discretionary: none,
    unknown: none,
  },
  payslip: null,
  outlook: {
    month_end: {
      expected_income_cents: 0,
      expected_charges_cents: 52000,
      usual_spending_cents: 13000,
      months_used: 3,
      result_cents: 109000,
    },
    expected_by_category: {},
    together: null,
    different: [],
    income_from: [{ name: "Four Weeks Ltd", amount_cents: 200000, transaction_id: 9 }],
    bank_from: null,
    missing_statements: 0,
  },
  week: {
    income_cents: 50000,
    expected_income_cents: 0,
    income_by_category: { 1: 50000 },
    budget_by_category: { 5: 7000 },
    this_week: {
      from: "2026-03-16",
      spent_cents: 4500,
      by_category: { 5: 4500 },
      left_by_category: { 5: 2500 },
    },
  },
};
const empty = { total_cents: 0, items: [], categories: [], usual: [] };
const routes = {
  "GET /api/briefing": report,
  "GET /api/trend": [],
  "GET /api/own-parties": { own: [], suggested: [] },
  "GET /api/categories": [],
  "GET /api/accounts": [],
};

beforeEach(() => localStorage.clear());

test("by the week the lines still add up to the result", () => {
  const week = byWeek(report);
  const end = week.outlook.month_end!;
  expect(week.net.income_cents).toBe(50000); // four-weekly wages, not 46154
  expect(end.result_cents).toBe(50000 - 6000 - 12000 - 3000);
  expect(week.groups[1]!.budget_cents).toBe(7000);
  expect(report.net.income_cents).toBe(200000);
});

test("the switch shows the week, and is remembered", async () => {
  fakeServer(routes);
  const user = userEvent.setup();
  const { unmount } = renderWithApp(<Budget />);
  await screen.findByText("Expected to be left this month");
  await user.click(screen.getByRole("button", { name: "Per week" }));
  screen.getByText("Expected to be left a week");
  screen.getByText("€290.00");
  screen.getByText(/This week so far: €45.00 spent/);
  screen.getByText(/€25.00 left until Sunday/);
  unmount();
  renderWithApp(<Budget />);
  await screen.findByText("Expected to be left a week");
});

test("received opens who paid, in real amounts", async () => {
  fakeServer(routes);
  const user = userEvent.setup();
  renderWithApp(<Budget />);
  await user.click(await screen.findByRole("button", { name: /Received so far/ }));
  const sheet = within(screen.getByRole("dialog"));
  sheet.getByText("Four Weeks Ltd");
  sheet.getByText(/That is €500.00 a week/);
});

test("the chart opens what is in that part", async () => {
  fakeServer({
    ...routes,
    "GET /api/briefing/details": {
      ...empty,
      total_cents: 26000,
      items: [
        { name: "Market", date: "2026-03-02", amount_cents: 9000, rhythm: null, is_late: false },
      ],
      categories: [{ category_id: 5, key: "groceries", custom_name: null, cents: 26000, count: 4 }],
    },
  });
  const user = userEvent.setup();
  renderWithApp(<Budget />);
  await user.click(await screen.findByRole("button", { name: /^Essential/ }));
  const sheet = within(screen.getByRole("dialog"));
  await sheet.findByText("Market");
  sheet.getByText("4 payments");
});

test("usual spending shows its months and the sum", async () => {
  fakeServer({
    ...routes,
    "GET /api/briefing/details": {
      ...empty,
      usual: [
        {
          is_card: false,
          months: [
            { period: "2026-01", cents: 20000 },
            { period: "2026-02", cents: 40300 },
          ],
          middle_cents: 40300,
          days_left: 10,
          days: 31,
          cents: 13000,
        },
      ],
    },
  });
  const user = userEvent.setup();
  renderWithApp(<Budget />);
  await user.click(await screen.findByRole("button", { name: /Usual spending/ }));
  await screen.findByText(/10 of the 31 days are still to come, so that makes €130.00/);
});

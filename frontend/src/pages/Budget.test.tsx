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
  still_to_save_cents: null,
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
      saved_cents: 0,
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
const empty = { total_cents: 0, items: [], categories: [], usual: null };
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
  await screen.findByText("Left to spend on the side this month");
  await user.click(screen.getByRole("button", { name: "Per week" }));
  screen.getByText("Left to spend on the side a week");
  screen.getByText("€290.00");
  screen.getByText(/This week so far: €45.00 spent/);
  screen.getByText(/€25.00 left until Sunday/);
  unmount();
  renderWithApp(<Budget />);
  await screen.findByText("Left to spend on the side a week");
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

test("the habits show what still comes, and what was left out", async () => {
  fakeServer({
    ...routes,
    "GET /api/briefing/details": {
      ...empty,
      total_cents: 13000,
      items: [
        {
          name: "Sunny Flights",
          date: "2026-02-10",
          amount_cents: 120000,
          rhythm: null,
          is_late: false,
        },
      ],
      usual: {
        months: 6,
        days: 31,
        days_left: 10,
        card_days_left: 28,
        has_card: true,
        one_offs_monthly_cents: 20000,
        habits: [
          {
            category_id: 5,
            key: "groceries",
            custom_name: null,
            monthly_cents: 40300,
            cents: 13000,
            is_capped: true,
          },
        ],
      },
    },
  });
  const user = userEvent.setup();
  renderWithApp(<Budget />);
  await user.click(await screen.findByRole("button", { name: /Your habits until/ }));
  const sheet = within(screen.getByRole("dialog"));
  await sheet.findByText("Usually €403.00 a month, no more left in the jar");
  sheet.getByText("Sunny Flights");
  sheet.getByText(/about €200.00 a month/);
  sheet.getByText(/not known yet for 28 days/);
});

test("money taken from savings adds to what is left", async () => {
  const end = { ...report.outlook.month_end!, saved_cents: -35000, result_cents: 144000 };
  fakeServer({
    ...routes,
    "GET /api/briefing": {
      ...report,
      saved_cents: -35000,
      outlook: { ...report.outlook, month_end: end },
    },
  });
  renderWithApp(<Budget />);
  await screen.findByRole("button", { name: /savings.*€350.00/ });
  screen.getByText("€1,440.00");
});

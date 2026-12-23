import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import type { Jar, Plan } from "../lib/types";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { SpendingHabits } from "./SpendingHabits";

const jar: Jar = {
  category_id: 5,
  key: "groceries",
  custom_name: null,
  is_chosen: false,
  cents: 40000,
  weekly_cents: null,
  fixed_cents: 0,
  average_cents: 39000,
  suggested_cents: 40000,
  is_lowered: false,
  spent_cents: 0,
  left_cents: 40000,
  week: null,
};
const plan: Plan = {
  is_started: true,
  months_used: 3,
  income: { cents: 300000, usual_cents: 300000, is_own: false },
  fixed: { cents: 0, lines: [] },
  uncategorized_cents: 0,
  bills: {
    account_id: null,
    lines: [],
    steady_cents: 0,
    monthly_cents: 0,
    catch_up_name: null,
    saved_cents: 0,
  },
  jars: [
    jar,
    { ...jar, category_id: 6, key: "fuel", is_chosen: true },
    { ...jar, category_id: 7, key: "pets", cents: 0, suggested_cents: 0 },
  ],
  left_cents: 220000,
  shares: { emergency: 50, goals: 30, leisure: 20 },
  emergency: {
    account_id: null,
    target_cents: null,
    suggested_cents: 120000,
    saved_cents: 0,
    monthly_cents: 0,
    ready_on: null,
  },
  goals: [],
  leisure_cents: 220000,
  set_aside_cents: 0,
  moves: [],
};

function open(routes: Record<string, unknown> = {}) {
  const server = fakeServer({
    "GET /api/plan": plan,
    "GET /api/accounts": [],
    "PUT /api/budget": { ok: true },
    "PATCH /api/plan": plan,
    ...routes,
  });
  renderWithApp(<SpendingHabits />);
  return { server, user: userEvent.setup() };
}

test("a suggestion can be taken over by the week, and is converted", async () => {
  const { server, user } = open();
  await user.click(await screen.findByRole("button", { name: /^Groceries/ }));
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Per week" }));
  screen.getByText("That is €400.01 a month");
  await user.clear(screen.getByLabelText("Budget per week"));
  await user.type(screen.getByLabelText("Budget per week"), "100");
  screen.getByText("That is €433.33 a month");
  await user.click(screen.getByRole("button", { name: "Save budget" }));
  await waitFor(() =>
    expect(server.sent("PUT /api/budget")).toEqual([
      { budgets: [{ category_id: 5, weekly_budget_cents: 10000 }] },
    ]),
  );
});

test("all suggestions at once leave own choices alone", async () => {
  const { server, user } = open();
  await user.click(await screen.findByRole("button", { name: "Use the suggestion" }));
  await waitFor(() =>
    expect(server.sent("PUT /api/budget")).toEqual([
      { budgets: [{ category_id: 5, monthly_budget_cents: 40000 }] },
    ]),
  );
});

test("the shares always add up to a hundred", async () => {
  const { server, user } = open();
  await user.click(await screen.findByRole("button", { name: "Change shares" }));
  const emergency = screen.getByLabelText("Emergency fund, in %");
  await user.clear(emergency);
  await user.type(emergency, "80");
  expect(screen.getByRole("button", { name: "Save" }).hasAttribute("disabled")).toBe(true);
  await user.clear(emergency);
  await user.type(emergency, "60");
  screen.getByText("Leisure gets 10%");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(server.sent("PATCH /api/plan")).toEqual([
      { emergency_share: 60, goals_share: 30, leisure_share: 10 },
    ]),
  );
});

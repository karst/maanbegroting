import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { Accounts } from "./Accounts";

const card = {
  id: 4,
  name: "Card",
  account_type: "credit_card",
  budget_scope: "solo",
  tracking_mode: "csv_only",
  iban: null,
  match_aliases: [],
  opening_balance_cents: 0,
  last_reconciled_at: null,
  bank_connection_id: null,
  is_archived: false,
  balance_cents: -1000,
  card_cycle: {
    period_end_day: 31,
    charge_day: 12,
    has_statements: true,
    own_period_end_day: null,
    own_charge_day: 14,
  },
  parent_id: null,
  auto_parent_id: null,
  parent_account_id: null,
  stands_alone: false,
};

test("a credit card shows its days, and they can be changed or made automatic again", async () => {
  const server = fakeServer({
    "GET /api/accounts": [card],
    "GET /api/bank": { is_configured: false, redirect_url: "https://b.test", connections: [] },
    "GET /api/own-parties": { own: [], suggested: [] },
    "PATCH /api/accounts/4": card,
  });
  const user = userEvent.setup();
  renderWithApp(<Accounts />);
  await user.click(await screen.findByRole("button", { name: /Card/ }));
  screen.getByText("End of the month");
  screen.getByText("From your statements");
  screen.getByText("Day 14");
  screen.getByText("Set by you");
  await user.click(screen.getByRole("button", { name: "Edit account" }));
  await user.selectOptions(screen.getByLabelText("Last day of each period"), "20");
  await user.selectOptions(screen.getByLabelText(/^Charged on/), "Automatic (Day 12)");
  await user.click(screen.getByRole("button", { name: "Save account" }));
  await waitFor(() => expect(server.sent("PATCH /api/accounts/4")).toHaveLength(1));
  expect(server.sent("PATCH /api/accounts/4")[0]).toMatchObject({
    card_period_end_day: 20,
    card_charge_day: null,
  });
});

test("savings are shown under their main account, which can be changed", async () => {
  const plain = { ...card, card_cycle: null, account_type: "personal" };
  const pot = { ...plain, id: 3, name: "Pot", account_type: "savings", parent_id: 1, auto_parent_id: 1 };
  const server = fakeServer({
    "GET /api/accounts": [
      { ...plain, id: 1, name: "Daily" },
      { ...plain, id: 2, name: "Together", account_type: "joint" },
      pot,
    ],
    "GET /api/bank": { is_configured: false, redirect_url: "https://b.test", connections: [] },
    "GET /api/own-parties": { own: [], suggested: [] },
    "PATCH /api/accounts/3": pot,
  });
  const user = userEvent.setup();
  renderWithApp(<Accounts />);
  await screen.findByRole("button", { name: /Pot/ });
  const rows = screen.getAllByRole("button", { name: /Daily|Together|Pot/ });
  expect(rows.map((row) => row.textContent?.match(/Daily|Together|Pot/)?.[0])).toEqual([
    "Daily",
    "Pot",
    "Together",
  ]);
  await user.click(rows[1]!);
  await user.click(screen.getByRole("button", { name: "Edit account" }));
  screen.getByRole("option", { name: "Automatic (Daily)" });
  await user.selectOptions(screen.getByLabelText("Belongs to"), "Together");
  await user.click(screen.getByRole("button", { name: "Save account" }));
  await waitFor(() =>
    expect(server.sent("PATCH /api/accounts/3")[0]).toMatchObject({
      parent_account_id: 2,
      stands_alone: false,
    }),
  );
});

const connected = (...names: string[]) => ({
  is_configured: true,
  can_reset: false,
  redirect_url: "https://b.test",
  connections: names.map((bank_name, id) => ({
    id,
    bank_name,
    status: "active",
    days_left: 100,
    last_synced_at: null,
    last_error: null,
    account_ids: [],
  })),
});
const shared = { "GET /api/accounts": [card], "GET /api/own-parties": { own: [], suggested: [] } };

test("PayPal can be linked beside a bank", async () => {
  const server = fakeServer({
    ...shared,
    "GET /api/bank": connected("ING"),
    "GET /api/bank/banks": ["ING", "PayPal"],
    "POST /api/bank/connections": { url: "#paypal" },
  });
  const user = userEvent.setup();
  renderWithApp(<Accounts />);
  await user.click(await screen.findByRole("button", { name: "Link PayPal" }));
  await user.click(await screen.findByRole("button", { name: "I linked it, go to PayPal" }));
  await waitFor(() =>
    expect(server.sent("POST /api/bank/connections")).toEqual([{ bank_name: "PayPal", country: "NL" }]),
  );
});

test("when PayPal is not offered, importing a file is", async () => {
  fakeServer({ ...shared, "GET /api/bank": connected("ING"), "GET /api/bank/banks": ["ING"] });
  const user = userEvent.setup();
  renderWithApp(<Accounts />);
  await user.click(await screen.findByRole("button", { name: "Link PayPal" }));
  await screen.findByText(/import a CSV file from PayPal/);
});

test("a linked PayPal is not offered again", async () => {
  fakeServer({ ...shared, "GET /api/bank": connected("ING", "PayPal") });
  renderWithApp(<Accounts />);
  await screen.findByRole("heading", { name: "PayPal" });
  expect(screen.queryByRole("button", { name: "Link PayPal" })).toBeNull();
});

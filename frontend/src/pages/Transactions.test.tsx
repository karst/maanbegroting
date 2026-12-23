import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { Transactions } from "./Transactions";

beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-22T12:00:00") }));
afterEach(() => vi.useRealTimers());

const empty = {
  "GET /api/transactions": { total: 0, items: [] },
  "GET /api/transfers": [],
  "GET /api/categories": [],
  "GET /api/accounts": [],
  "GET /api/card": { settlements: [], current: null },
  "GET /api/predictions": { items: [], dismissed: [], history: {} },
};

test("looks up to a year ahead, and opens at this month again", async () => {
  fakeServer(empty);
  const user = userEvent.setup();
  const first = renderWithApp(<Transactions />);
  await screen.findByText("December 2026");
  await screen.findByText("No transactions this month");
  const next = screen.getByRole("button", { name: "Next month" });
  await user.click(next);
  await screen.findByText("January 2027");
  await screen.findByText("Nothing predicted for this month");
  expect(screen.queryByText("No transactions this month")).toBeNull();
  for (let i = 0; i < 11; i++) await user.click(next);
  await screen.findByText("December 2027");
  expect(next.hasAttribute("disabled")).toBe(true);
  first.unmount();
  renderWithApp(<Transactions />);
  await screen.findByText("December 2026");
});

test("transfers are merged in the full list, and keep their direction per account", async () => {
  const transfer = {
    id: 7,
    account_id: 1,
    transfer_account_id: 2,
    is_internal_transfer: true,
    amount_cents: -10000,
    counterparty_name: "",
    booked_on: "2026-12-10",
    documents: [],
  };
  fakeServer({
    ...empty,
    "GET /api/accounts": [
      { id: 1, name: "Daily" },
      { id: 2, name: "Jar" },
    ],
    "GET /api/transactions": { total: 1, items: [transfer] },
  });
  const user = userEvent.setup();
  renderWithApp(<Transactions />);
  await screen.findByText("±€100.00");
  await user.click(screen.getByRole("button", { name: "Savings account" }));
  await screen.findByText("-€100.00");
  const asked = vi
    .mocked(fetch)
    .mock.calls.map(([url]) => String(url))
    .filter((u) => u.includes("/transactions"));
  expect(asked[0]).toContain("merge_transfers=true");
  expect(asked.at(-1)).not.toContain("merge_transfers");
});

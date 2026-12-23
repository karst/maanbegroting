import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import type { Transaction } from "../lib/types";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { RoutedRow, TransactionRow } from "./TransactionRow";
import { TransactionSheet } from "./TransactionSheet";

const accounts = [
  { id: 1, name: "Daily" },
  { id: 2, name: "Holiday jar" },
];
const transfer = {
  id: 7,
  account_id: 1,
  transfer_account_id: 2,
  is_internal_transfer: true,
  amount_cents: -10000,
  counterparty_name: "Oranje spaarrekening H12345678",
  documents: [],
} as unknown as Transaction;

test("money to an own account shows the name the person gave it", async () => {
  fakeServer({ "GET /api/accounts": accounts });
  renderWithApp(<TransactionRow transaction={transfer} />);
  await screen.findByText("Holiday jar");
  expect(screen.queryByText(/Oranje/)).toBeNull();
  screen.getByText("Own transfer from Daily");
});

test("money from an own account says where it arrived", async () => {
  fakeServer({ "GET /api/accounts": accounts });
  renderWithApp(<TransactionRow transaction={{ ...transfer, amount_cents: 10000 }} />);
  await screen.findByText("Holiday jar");
  screen.getByText("Own transfer to Daily");
});

test("without a known other account the bank's own text stays", async () => {
  fakeServer({ "GET /api/accounts": accounts });
  renderWithApp(<TransactionRow transaction={{ ...transfer, transfer_account_id: null }} />);
  await screen.findByText("Own transfer from Daily");
  screen.getByText("Oranje spaarrekening H12345678");
});

test("ordinary payments keep the name of the shop", async () => {
  fakeServer({ "GET /api/accounts": accounts });
  const payment = { ...transfer, is_internal_transfer: false, transfer_account_id: null };
  renderWithApp(<TransactionRow transaction={{ ...payment, counterparty_name: "Bakker" }} />);
  await screen.findByText("Bakker");
  screen.getByText("No category");
});

test("in a link each side is named after the account it is on", async () => {
  fakeServer({
    "GET /api/accounts": accounts,
    "GET /api/categories": [],
    "GET /api/transfers": [
      {
        id: 1,
        kind: "own_accounts",
        status: "confirmed",
        members: [
          { role: "outgoing", transaction: { ...transfer, booked_on: "2026-03-01" } },
          {
            role: "incoming",
            transaction: {
              ...transfer,
              id: 8,
              account_id: 2,
              transfer_account_id: 1,
              amount_cents: 10000,
              booked_on: "2026-03-01",
            },
          },
        ],
      },
    ],
  });
  const open = { ...transfer, booked_on: "2026-03-01", category_id: null, user_note: null };
  renderWithApp(<TransactionSheet transaction={open} onClose={() => {}} />);
  const note = await screen.findByText(/To this account/);
  expect(note.closest("div")!.textContent).toContain("Holiday jar");
  // Both sides, in the order the money went, under one neutral amount.
  const text = document.body.textContent!;
  expect(text).toContain("±€100.00");
  expect(text.indexOf("From this account")).toBeLessThan(text.indexOf("To this account"));
  expect(text).toMatch(/Daily-€100.00.*Holiday jar\+€100.00/);
});

test("one row says where the money came from and went, whichever side it is", async () => {
  fakeServer({ "GET /api/accounts": accounts });
  const arrived = { ...transfer, account_id: 2, transfer_account_id: 1, amount_cents: 10000 };
  for (const side of [transfer, arrived]) {
    const { unmount } = renderWithApp(<RoutedRow transaction={side} onOpen={() => {}} />);
    const row = await screen.findByRole("button", { name: /Daily.*to.*Holiday jar.*±€100.00/ });
    expect(row.textContent).not.toContain("Oranje");
    unmount();
  }
});

test("an account without transactions in the app is still named", async () => {
  const open = { ...transfer, booked_on: "2026-03-01", description: "", user_note: null };
  fakeServer({
    "GET /api/accounts": accounts,
    "GET /api/categories": [],
    "GET /api/transfers": [
      {
        id: 1,
        kind: "own_accounts",
        status: "confirmed",
        members: [{ role: "outgoing", transaction: open }],
      },
    ],
  });
  renderWithApp(<TransactionSheet transaction={open} onClose={() => {}} />);
  const side = (await screen.findByText("To this account")).closest("div")!;
  expect(side.textContent).toContain("Holiday jar");
  screen.getByText("The app has no transaction for this side.");
});

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import type { Transaction } from "../lib/types";
import { renderWithApp } from "../test/render";
import { fakeServer, Status } from "../test/server";
import { DocumentPanel } from "./DocumentPanel";

const transaction = { id: 7, amount_cents: -1000, documents: ["receipt"] } as unknown as Transaction;
const receipt = {
  id: 1,
  doc_type: "receipt",
  parse_status: "needs_review",
  has_file: true,
  fields: { total_cents: 1000 },
  items: [
    { item_name: "Bread", quantity: 1, line_total_cents: 400, discount_cents: 0, sub_category: null },
    { item_name: "Milk", quantity: 1, line_total_cents: 500, discount_cents: 0, sub_category: "dairy" },
  ],
  difference_cents: -100,
};

test("the difference with the bank amount updates while correcting lines", async () => {
  const server = fakeServer({
    "GET /api/transactions/7/receipt": receipt,
    "PUT /api/transactions/7/receipt": { ...receipt, parse_status: "confirmed" },
  });
  const user = userEvent.setup();
  renderWithApp(<DocumentPanel transaction={transaction} />);
  await screen.findByText(/€1.00 less than/);
  const price = screen.getByLabelText("Price of line 2");
  await user.clear(price);
  await user.type(price, "6,00");
  await screen.findByText("Matches the payment exactly");
  await user.click(screen.getByRole("button", { name: "Save receipt" }));
  await waitFor(() => expect(server.sent("PUT /api/transactions/7/receipt")).toHaveLength(1));
  const { items } = server.sent("PUT /api/transactions/7/receipt")[0] as typeof receipt;
  expect(items.map((i) => i.line_total_cents)).toEqual([400, 600]);
});

test("an amount that cannot be read blocks saving", async () => {
  fakeServer({ "GET /api/transactions/7/receipt": receipt });
  const user = userEvent.setup();
  renderWithApp(<DocumentPanel transaction={transaction} />);
  await user.type(await screen.findByLabelText("Price of line 1"), "x");
  const save = screen.getByRole("button", { name: "Save receipt" }) as HTMLButtonElement;
  expect(save.disabled).toBe(true);
});

test("a wrong file type is explained", async () => {
  fakeServer({ "POST /api/transactions/7/receipt": new Status(415, "unsupported_file_type") });
  const user = userEvent.setup({ applyAccept: false });
  renderWithApp(<DocumentPanel transaction={{ ...transaction, documents: [] }} />);
  const input = document.querySelector<HTMLInputElement>("input[type=file]")!;
  await user.upload(input, new File(["x"], "a.heic"));
  expect((await screen.findAllByText(/PDF, JPG, PNG or WebP/)).length).toBeGreaterThan(0);
});

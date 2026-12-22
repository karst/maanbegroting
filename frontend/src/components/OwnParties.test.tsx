import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { IncomeFrom, OwnPartyAccounts, OwnQuestions } from "./OwnParties";

const list = {
  own: [{ id: 3, name: "Other bank", iban: "NL00TEST0000000088" }],
  suggested: [{ name: "T Tester", in_cents: 100000, out_cents: 40000, transaction_id: 12 }],
};

test("asks whether a party is an own account", async () => {
  const server = fakeServer({ "GET /api/own-parties": list, "POST /api/own-parties": {} });
  const user = userEvent.setup();
  renderWithApp(<OwnQuestions />);
  await screen.findByText("€1,000.00 came in, €400.00 went out");
  await user.click(screen.getByRole("button", { name: "T Tester is someone else" }));
  await waitFor(() =>
    expect(server.sent("POST /api/own-parties")).toEqual([{ transaction_id: 12, is_own: false }]),
  );
});

test("income can be marked as own money", async () => {
  const server = fakeServer({ "POST /api/own-parties": { transactions: 4 } });
  const user = userEvent.setup();
  renderWithApp(<IncomeFrom parties={[{ name: "Pot", amount_cents: 5000, transaction_id: 8 }]} />);
  await user.click(screen.getByRole("button", { name: "Pot is my own account" }));
  await waitFor(() =>
    expect(server.sent("POST /api/own-parties")).toEqual([{ transaction_id: 8, is_own: true }]),
  );
});

test("a marked account can be undone", async () => {
  const server = fakeServer({
    "GET /api/own-parties": list,
    "DELETE /api/own-parties/3": { ok: true },
  });
  const user = userEvent.setup();
  renderWithApp(<OwnPartyAccounts />);
  await user.click(await screen.findByRole("button", { name: "Other bank is not my own account" }));
  await waitFor(() => expect(server.sent("DELETE /api/own-parties/3")).toHaveLength(1));
});

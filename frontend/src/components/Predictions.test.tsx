import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { Predictions } from "./Predictions";

const pay = {
  kind: "income",
  source: "income:employer",
  name: "Employer",
  date: "2026-12-23",
  amount_cents: 50000,
  is_late: false,
  account_id: 1,
  subscription_id: null,
};
const music = {
  ...pay,
  kind: "charge",
  source: "subscription:3",
  name: "Music",
  date: "2026-12-15",
  amount_cents: -1099,
  is_late: true,
  account_id: 2,
};
const accounts = [
  { id: 1, account_type: "personal" },
  { id: 2, account_type: "joint" },
];
const removed = { id: 9, name: "Gym", date: "2026-12-28", amount_cents: -2500 };

test("shows what is still expected and what is late", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [] },
    "GET /api/accounts": accounts,
  });
  renderWithApp(<Predictions accountType={null} />);
  await screen.findByText("Employer");
  screen.getByText("+€500.00");
  screen.getByText("Expected 23 Dec");
  screen.getByText("Expected 15 Dec, not seen yet");
});

test("hiding is remembered", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [] },
    "GET /api/accounts": accounts,
  });
  const user = userEvent.setup();
  const first = renderWithApp(<Predictions accountType={null} />);
  await user.click(await screen.findByRole("button", { name: "Hide" }));
  expect(screen.queryByText("Employer")).toBeNull();
  first.unmount();
  renderWithApp(<Predictions accountType={null} />);
  await user.click(await screen.findByRole("button", { name: "Show 2" }));
  await screen.findByText("Employer");
});

test("one prediction can be removed", async () => {
  const server = fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [] },
    "GET /api/accounts": accounts,
    "POST /api/predictions/dismissed": removed,
  });
  const user = userEvent.setup();
  renderWithApp(<Predictions accountType={null} />);
  await user.click(
    await screen.findByRole("button", { name: "Employer on 23 Dec is not happening" }),
  );
  await waitFor(() =>
    expect(server.sent("POST /api/predictions/dismissed")).toEqual([
      { source: "income:employer", date: "2026-12-23" },
    ]),
  );
});

test("a removed prediction can be put back", async () => {
  const server = fakeServer({
    "GET /api/predictions": { items: [], dismissed: [removed] },
    "GET /api/accounts": accounts,
    "DELETE /api/predictions/dismissed/9": { ok: true },
  });
  const user = userEvent.setup();
  renderWithApp(<Predictions accountType={null} />);
  await user.click(await screen.findByText("1 removed"));
  await user.click(screen.getByRole("button", { name: "Put back Gym" }));
  await waitFor(() => expect(server.sent("DELETE /api/predictions/dismissed/9")).toHaveLength(1));
});

test("follows the account filter", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [removed] },
    "GET /api/accounts": accounts,
  });
  renderWithApp(<Predictions accountType="joint" />);
  await screen.findByText("Music");
  expect(screen.queryByText("Employer")).toBeNull();
});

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

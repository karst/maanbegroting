import { screen } from "@testing-library/react";
import { test } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { Subscriptions } from "./Subscriptions";

const film = {
  id: 1,
  name: "Streamflix",
  amount_cents: 999,
  previous_amount_cents: null,
  cadence: "monthly",
  tag: null,
  review_status: "accepted",
  price_if_reenabled_cents: null,
  category_id: null,
  last_seen_on: "2026-03-10",
  next_expected_on: "2026-04-10",
  via_paypal: true,
};

test("shows what runs through PayPal, and how much together", async () => {
  fakeServer({
    "GET /api/subscriptions": [
      film,
      { ...film, id: 2, name: "Gym", amount_cents: 2500, via_paypal: false },
      { ...film, id: 3, name: "Attic", amount_cents: 1200, cadence: "yearly" },
    ],
    "GET /api/dashboard": { radar: { sinking_funds: [] } },
  });
  renderWithApp(<Subscriptions />);
  await screen.findByRole("button", { name: /Streamflix.*through PayPal/ });
  screen.getByText(/Of which through PayPal: €\s?10[.,]99 a month/);
});

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import type { EnergyForecast } from "../lib/types";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { Energy } from "./Energy";

const energy: EnergyForecast = {
  kind: "energy",
  is_set: false,
  settings: null,
  year_from: "2026-05-01",
  year_to: "2027-04-30",
  usage: [
    { utility: "electricity", unit: "kWh", measured: 900, expected: 2500, days_measured: 120 },
    { utility: "gas", unit: "m³", measured: 300, expected: 1100, days_measured: 120 },
  ],
  skipped: [],
  missing: [],
  is_early: false,
  factor: null,
  factor_from: null,
  usual_advance_cents: 18000,
  advance_monthly_cents: null,
  advance_year_cents: null,
  expected_cents: null,
  difference_cents: null,
  advised_monthly_cents: null,
  status: null,
};

test("a contract is saved with precise tariffs, only for the meters there are", async () => {
  const server = fakeServer({
    "GET /api/energy": {
      meters: ["electricity", "gas"],
      contracts: [energy, { ...energy, kind: "water", usage: [] }],
    },
    "PUT /api/energy/energy": {},
  });
  const user = userEvent.setup();
  renderWithApp(<Energy />);
  await screen.findByText("about 2,500 kWh in the year");
  expect(screen.queryByRole("heading", { name: "Water" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Fill in your contract" }));
  await user.type(screen.getByLabelText("Electricity, euros per kWh"), "0,25347");
  await user.type(screen.getByLabelText("Gas, euros per m³"), "1.3");
  screen.getByText("From your bank: €180.00. Leave empty to follow that.");
  await user.type(screen.getByLabelText("Total costs, before what you had paid"), "2000");
  const save = screen.getByRole("button", { name: "Save contract" });
  expect(save.hasAttribute("disabled")).toBe(true); // half a yearly bill
  await user.clear(screen.getByLabelText("Total costs, before what you had paid"));
  await user.click(save);
  await waitFor(() => expect(server.sent("PUT /api/energy/energy")).toHaveLength(1));
  expect(server.sent("PUT /api/energy/energy")[0]).toMatchObject({
    electricity_microeur: 253470,
    gas_microeur: 1300000,
    advance_monthly_cents: null,
    statement_cents: null,
  });
});

test("says how the year is going to end", async () => {
  fakeServer({
    "GET /api/energy": {
      meters: ["electricity", "gas"],
      contracts: [
        {
          ...energy,
          is_set: true,
          expected_cents: 240000,
          advance_year_cents: 216000,
          difference_cents: -24000,
          advised_monthly_cents: 20000,
          status: "risk",
          skipped: [{ utility: "gas", unit: "m³", day: "2026-12-10", amount: 4812 }],
        },
      ],
    },
  });
  renderWithApp(<Energy />);
  await screen.findByText("Risk of paying extra");
  screen.getByText("€240");
  screen.getByText("1 day skipped, because the meter reading cannot be right");
  screen.getByText("4,812 m³");
  screen.getByText("An advance of €200.00 a month would fit.");
});

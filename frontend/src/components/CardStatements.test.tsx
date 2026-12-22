import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer, Status } from "../test/server";
import { CardStatements } from "./CardStatements";

beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-03-10T12:00:00") }));
afterEach(() => vi.useRealTimers());

const charge = { id: 9, booked_on: "2026-03-05", amount_cents: -107000 };
const asked = {
  transaction: charge,
  period_start: "2026-02-04",
  period_end: "2026-03-03",
  has_statement: false,
};
const running = {
  period_start: "2026-03-04",
  period_end: "2026-04-03",
  charge_on: "2026-04-07",
  seen_until: null,
  spent_cents: 0,
  purchases: 0,
};
const statement = {
  period_start: "2026-02-04",
  period_end: "2026-03-03",
  is_final: true,
  charged_on: "2026-03-05",
  spent_cents: 107000,
  purchases: [
    { date: "2026-02-20", name: "Bike shop", amount_cents: -107500 },
    { date: "2026-02-07", name: "Demoshop", amount_cents: 500 },
  ],
  compared: "new",
  only_in_file: [],
  only_in_app: [],
  settlement: charge,
};
const pdf = new File(["x"], "statement.pdf", { type: "application/pdf" });

test("asks for the statement, shows it, and adds it only after a yes", async () => {
  const server = fakeServer({
    "GET /api/card": { settlements: [asked], current: null },
    "POST /api/card/statements/read": statement,
    "POST /api/card/statements": { added: 3, removed: 0, linked: true },
  });
  const user = userEvent.setup();
  renderWithApp(<CardStatements period="2026-03" />);
  await screen.findByText("€1,070.00 was charged on 5 Mar. What was it for?");
  screen.getByText(/Add the statement of 4 Feb to 3 Mar\./);
  await user.upload(screen.getByLabelText("Add statement", { selector: "input" }), pdf);
  await screen.findByText("Matches the charge of 5 Mar exactly.");
  screen.getByText("Bike shop");
  expect(screen.queryByText(/not the month you were asked for/)).toBeNull();
  expect(server.sent("POST /api/card/statements")).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Add 2 purchases" }));
  await waitFor(() => expect(server.sent("POST /api/card/statements")).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("says so when it is the statement of another month", async () => {
  fakeServer({
    "GET /api/card": { settlements: [asked], current: null },
    "POST /api/card/statements/read": {
      ...statement,
      period_start: "2026-01-04",
      period_end: "2026-02-03",
      charged_on: "2026-02-05",
      settlement: null,
    },
  });
  const user = userEvent.setup();
  renderWithApp(<CardStatements period="2026-03" />);
  await user.upload(await screen.findByLabelText("Add statement", { selector: "input" }), pdf);
  await screen.findByText(/The statement of 4 Feb to 3 Mar is still needed/);
  screen.getByText(/The charge of 5 Feb is not in the app yet/);
  screen.getByRole("button", { name: "Add 2 purchases" }); // still usable
});

test("a file that is no statement is explained", async () => {
  fakeServer({
    "GET /api/card": { settlements: [asked], current: null },
    "POST /api/card/statements/read": new Status(422, "not_a_card_statement"),
  });
  const user = userEvent.setup();
  renderWithApp(<CardStatements period="2026-03" />);
  await user.upload(await screen.findByLabelText("Add statement", { selector: "input" }), pdf);
  expect((await screen.findAllByText(/not a credit card statement/)).length).toBeGreaterThan(0);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("keeps count of the running period", async () => {
  fakeServer({
    "GET /api/card": {
      settlements: [{ ...asked, has_statement: true }],
      current: { ...running, seen_until: "2026-03-09", spent_cents: 4500, purchases: 2 },
    },
  });
  renderWithApp(<CardStatements period="2026-03" />);
  // Nothing is needed, so it starts closed with only the amount.
  const drawer = await screen.findByRole("button", { name: /Credit card\s*€45.00 so far/ });
  expect(screen.queryByRole("button", { name: "Update overview" })).toBeNull();
  await userEvent.setup().click(drawer);
  screen.getByText("€1,070.00 on 5 Mar: statement added");
  screen.getByText("€45.00");
  screen.getByText("From 4 Mar up to 9 Mar. Charged around 7 Apr.");
  screen.getByRole("button", { name: "Update overview" });
});

test("shows nothing without a credit card", async () => {
  const server = fakeServer({ "GET /api/card": { settlements: [], current: null } });
  const { container } = renderWithApp(<CardStatements period="2026-03" />);
  await waitFor(() => expect(server.sent("GET /api/card")).toHaveLength(1));
  expect(container.querySelector("section")).toBeNull();
});

test("several statements are added at once, each for its own month", async () => {
  const january = {
    ...statement,
    period_start: "2026-01-04",
    period_end: "2026-02-03",
    charged_on: "2026-02-05",
    settlement: null,
  };
  const answers = [statement, new Status(422, "not_a_card_statement"), january, january];
  const server = fakeServer({
    "GET /api/card": { settlements: [asked], current: null },
    "POST /api/card/statements/read": () => answers.shift(),
    "POST /api/card/statements": { added: 3, removed: 0, linked: true },
  });
  const user = userEvent.setup();
  renderWithApp(<CardStatements period="2026-03" />);
  const names = ["march.pdf", "letter.pdf", "february.pdf", "copy.pdf"];
  await user.upload(
    await screen.findByLabelText("Add statement", { selector: "input" }),
    names.map((name) => new File([name], name)),
  );
  await screen.findByRole("heading", { name: "4 files" });
  expect(screen.queryByText(/not the month you were asked for/)).toBeNull();
  screen.getByText("letter.pdf");
  screen.getByText("Already added, nothing changes.");
  await user.click(screen.getByRole("button", { name: "Add 2 statements" }));
  await waitFor(() => expect(server.sent("POST /api/card/statements")).toHaveLength(2));
  const sent = server.sent("POST /api/card/statements") as FormData[];
  expect(sent.map((form) => (form.get("file") as File).name)).toEqual([
    "february.pdf",
    "march.pdf",
  ]);
});

test("a different statement of the same period only replaces when chosen", async () => {
  const server = fakeServer({
    "GET /api/card": { settlements: [asked], current: null },
    "POST /api/card/statements/read": {
      ...statement,
      compared: "different",
      only_in_file: [{ date: "2026-02-20", name: "Other bike shop", amount_cents: -107500 }],
      only_in_app: [{ date: "2026-02-20", name: "Bike shop", amount_cents: -107500 }],
    },
    "POST /api/card/statements": { added: 1, removed: 1, linked: true },
  });
  const user = userEvent.setup();
  renderWithApp(<CardStatements period="2026-03" />);
  await user.upload(await screen.findByLabelText("Add statement", { selector: "input" }), pdf);
  await screen.findByText("Other bike shop");
  expect(screen.queryByRole("button", { name: /^Add 2/ })).toBeNull();
  await user.click(screen.getByLabelText("Use this file instead"));
  await user.click(screen.getByRole("button", { name: "Add 2 purchases" }));
  await waitFor(() => expect(server.sent("POST /api/card/statements")).toHaveLength(1));
  expect(server.calls.some((c) => c.url.endsWith("?replace=true"))).toBe(true);
});

test("closed by choice, it stays closed but still says a statement is needed", async () => {
  fakeServer({ "GET /api/card": { settlements: [asked], current: running } });
  const user = userEvent.setup();
  const first = renderWithApp(<CardStatements period="2026-03" />);
  await screen.findByText(/What was it for/);
  await user.click(screen.getByRole("button", { name: "Credit card" }));
  first.unmount();
  renderWithApp(<CardStatements period="2026-03" />);
  await screen.findByRole("button", { name: /Credit card\s*Statement needed/ });
  expect(screen.queryByText(/What was it for/)).toBeNull();
});

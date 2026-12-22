import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { useApi } from "../lib/hooks";
import type { BankStatus } from "../lib/types";
import { renderWithApp } from "../test/render";
import { fakeServer, Status } from "../test/server";
import { BankSetup } from "./BankSetup";

const fresh = {
  is_configured: false,
  redirect_url: "https://budget.test/api/bank/callback",
  can_reset: false,
  connections: [],
};

function Guide({ onConnect }: { onConnect: () => void }) {
  const bank = useApi<BankStatus>("/bank");
  return bank.data ? <BankSetup status={bank.data} onConnect={onConnect} /> : null;
}

test("leads from nothing to choosing a bank, one step at a time", async () => {
  let status: BankStatus = fresh;
  const server = fakeServer({
    "GET /api/bank": () => status,
    "PUT /api/bank/app": () => {
      status = { ...fresh, is_configured: true, can_reset: true };
      return { ok: true };
    },
  });
  const user = userEvent.setup();
  const onConnect = vi.fn();
  const first = renderWithApp(<Guide onConnect={onConnect} />);
  await user.click(await screen.findByRole("button", { name: "Start" }));
  screen.getByText("Step 1 of 5");
  await user.click(screen.getByRole("button", { name: "I am logged in" }));
  screen.getByText("https://budget.test/api/bank/callback");
  // People leave for the other website here, so the place is remembered.
  first.unmount();
  renderWithApp(<Guide onConnect={onConnect} />);
  await screen.findByText("Step 2 of 5");
  await user.click(screen.getByRole("button", { name: "I have the file" }));
  const input = screen.getByLabelText("Choose the .pem file", { selector: "input" });
  await user.upload(input, new File(["key"], "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.pem"));
  await screen.findByText("Step 4 of 5");
  expect(server.sent("PUT /api/bank/app")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "All my accounts are linked" }));
  await user.click(screen.getByRole("button", { name: "Connect a bank" }));
  expect(onConnect).toHaveBeenCalled();
});

test("a renamed file asks for the application ID", async () => {
  const answers = [new Status(422, "app_id_needed"), { ok: true }];
  const server = fakeServer({
    "GET /api/bank": fresh,
    "PUT /api/bank/app": () => answers.shift(),
  });
  localStorage.setItem("bank-setup-step", "3");
  const user = userEvent.setup();
  renderWithApp(<Guide onConnect={() => {}} />);
  const input = await screen.findByLabelText("Choose the .pem file", { selector: "input" });
  await user.upload(input, new File(["key"], "key.pem"));
  await user.type(await screen.findByLabelText("Application ID"), "the-id");
  await user.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(server.sent("PUT /api/bank/app")).toHaveLength(2));
  expect((server.sent("PUT /api/bank/app")[1] as FormData).get("app_id")).toBe("the-id");
});

test("without https it says what to do first", async () => {
  fakeServer({
    "GET /api/bank": { ...fresh, redirect_url: "http://localhost:8746/api/bank/callback" },
  });
  renderWithApp(<Guide onConnect={() => {}} />);
  await screen.findByText("First give this app an https address");
  expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
});

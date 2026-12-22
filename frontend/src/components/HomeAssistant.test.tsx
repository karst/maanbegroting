import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { HomeAssistant } from "./HomeAssistant";

const energy = { meters: [], contracts: [] };

test("shows a code to connect with", async () => {
  const server = fakeServer({
    "GET /api/energy": energy,
    "GET /api/integrations/ha": { status: "none", users: [], origins: [], last_seen_at: null },
    "POST /api/integrations/ha/pair": {
      code: "ABCD-EFGH-2345",
      expires_at: "2026-12-23T10:00:00Z",
    },
  });
  const user = userEvent.setup();
  renderWithApp(<HomeAssistant />);
  await user.click(await screen.findByRole("button", { name: "Connect" }));
  expect(server.sent("POST /api/integrations/ha/pair")).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Show the code" }));
  await screen.findByText("ABCD-EFGH-2345");
});

test("shows who has access, and asks before it ends that", async () => {
  const server = fakeServer({
    "GET /api/energy": energy,
    "GET /api/integrations/ha": {
      status: "active",
      users: ["First", "Second"],
      origins: ["https://home.test"],
      last_seen_at: null,
    },
    "POST /api/integrations/ha/unlink": {},
  });
  const user = userEvent.setup();
  renderWithApp(<HomeAssistant />);
  await screen.findByText("Can open it: First and Second");
  await user.click(screen.getByRole("button", { name: "Disconnect" }));
  expect(server.sent("POST /api/integrations/ha/unlink")).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Yes, disconnect" }));
  await waitFor(() => expect(server.sent("POST /api/integrations/ha/unlink")).toHaveLength(1));
});

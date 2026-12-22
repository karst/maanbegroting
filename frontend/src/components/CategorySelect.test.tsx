import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { CategorySelect } from "./CategorySelect";

test("a category made on the spot is chosen right away", async () => {
  const server = fakeServer({
    "GET /api/categories": [{ id: 4, key: "transport", kind: "expense", categories: [] }],
    "POST /api/categories": { id: 77 },
  });
  const user = userEvent.setup();
  const onChange = vi.fn();
  renderWithApp(<CategorySelect value={null} onChange={onChange} />);
  await user.click(screen.getByRole("button", { name: "Create your own category" }));
  const dialog = within(screen.getByRole("dialog"));
  await user.type(dialog.getByLabelText("Name"), "Boat");
  await user.selectOptions(dialog.getByLabelText("Group"), "4");
  await user.click(dialog.getByRole("button", { name: "Add category" }));
  await waitFor(() => expect(onChange).toHaveBeenCalledWith(77));
  expect(server.sent("POST /api/categories")).toEqual([
    { group_id: 4, custom_name: "Boat", monthly_budget_cents: 0 },
  ]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

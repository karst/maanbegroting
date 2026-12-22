import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { renderWithApp } from "../test/render";
import { PeriodPicker } from "./ui";

beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-22T12:00:00") }));
afterEach(() => vi.useRealTimers());

function Page({ last }: { last?: string }) {
  const [period, setPeriod] = useState("2026-12");
  return <PeriodPicker period={period} last={last} onChange={setPeriod} />;
}

test("tapping the month lets you jump to any month and back", async () => {
  const user = userEvent.setup();
  renderWithApp(<Page />);
  await user.click(screen.getByRole("button", { name: "December 2026" }));
  const sheet = within(screen.getByRole("dialog"));
  expect(sheet.getByRole("button", { name: "Next year" }).hasAttribute("disabled")).toBe(true);
  await user.click(sheet.getByRole("button", { name: "Previous year" }));
  await user.click(sheet.getByRole("button", { name: "March 2025" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(screen.getByRole("button", { name: "March 2025" }));
  await user.click(screen.getByRole("button", { name: "Back to this month" }));
  screen.getByRole("button", { name: "December 2026" });
});

test("months after the last one cannot be chosen", async () => {
  const user = userEvent.setup();
  renderWithApp(<Page last="2027-02" />);
  await user.click(screen.getByRole("button", { name: "December 2026" }));
  await user.click(screen.getByRole("button", { name: "Next year" }));
  const isOff = (name: string) => screen.getByRole("button", { name }).hasAttribute("disabled");
  expect([isOff("February 2027"), isOff("March 2027")]).toEqual([false, true]);
});

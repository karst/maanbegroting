import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import "../lib/i18n";
import { Sheet } from "./ui";

beforeEach(() => window.history.replaceState({ idx: 3 }, "", "/transactions"));

function swipe(from: number, to: number, { x = 0, release = true } = {}) {
  const target = screen.getByText("Content");
  const at = (clientX: number, clientY: number) => ({ touches: [{ clientX, clientY }] });
  fireEvent.touchStart(target, at(0, from));
  // fireEvent answers false when the page kept the browser from scrolling.
  const scrolls = [0.1, 0.5, 1].map((part) =>
    fireEvent.touchMove(target, at(x * part, from + (to - from) * part)),
  );
  if (release) fireEvent.touchEnd(target, { touches: [] });
  return scrolls;
}

function setup() {
  const onClose = vi.fn();
  render(
    <Sheet title="Card" onClose={onClose}>
      Content
    </Sheet>,
  );
  return { onClose, dialog: screen.getByRole("dialog") };
}

test("swiping down moves the card along and closes it", async () => {
  const { onClose, dialog } = setup();
  expect(swipe(100, 400, { release: false })).toEqual([false, false, false]);
  expect(dialog.style.transform).toBe("translateY(300px)");
  fireEvent.touchEnd(dialog, { touches: [] });
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
});

test("a small movement springs back", async () => {
  const { onClose, dialog } = setup();
  fireEvent.touchStart(dialog, { touches: [{ clientX: 0, clientY: 100 }] });
  fireEvent.touchMove(dialog, { touches: [{ clientX: 0, clientY: 120 }] });
  await new Promise((done) => setTimeout(done, 120)); // not a flick
  fireEvent.touchMove(dialog, { touches: [{ clientX: 0, clientY: 121 }] });
  fireEvent.touchEnd(dialog, { touches: [] });
  expect(dialog.style.transform).toBe("");
  await new Promise((done) => setTimeout(done, 350));
  expect(onClose).not.toHaveBeenCalled();
});

test("a short, quick flick closes the card", async () => {
  const { onClose, dialog } = setup();
  const at = (clientY: number) => ({ touches: [{ clientX: 0, clientY }] });
  fireEvent.touchStart(dialog, at(100));
  for (const y of [120, 150, 170, 171]) {
    await new Promise((done) => setTimeout(done, 12));
    fireEvent.touchMove(dialog, at(y)); // slows down at the very end, as a finger does
  }
  fireEvent.touchEnd(dialog, { touches: [] });
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
});

test("a card scrolled down scrolls back up first", () => {
  const { onClose, dialog } = setup();
  Object.defineProperty(dialog, "scrollTop", { value: 80 });
  expect(swipe(100, 400)).toEqual([true, true, true]);
  expect(dialog.style.transform).toBe("");
  expect(onClose).not.toHaveBeenCalled();
});

test("the page behind does not scroll when the card has nothing left to scroll", () => {
  setup(); // everything is 0 high in jsdom
  expect(swipe(400, 100)).toEqual([false, false, false]);
});

test("a sideways swipe is left alone", () => {
  const { dialog } = setup();
  expect(swipe(100, 110, { x: 200 })).toEqual([true, true, true]);
  expect(dialog.style.transform).toBe("");
});

test("swiping a card inside another only moves the one on top", () => {
  render(
    <Sheet title="Under" onClose={vi.fn()}>
      <Sheet title="Top" onClose={vi.fn()}>
        Content
      </Sheet>
    </Sheet>,
  );
  swipe(100, 200, { release: false });
  const [under, top] = screen.getAllByRole("dialog");
  expect([under?.style.transform, top?.style.transform]).toEqual(["", "translateY(100px)"]);
});

function Page() {
  const [open, setOpen] = useState<string[]>([]);
  return (
    <>
      <button type="button" onClick={() => setOpen(["First"])}>
        Open
      </button>
      {open.map((name) => (
        <Sheet key={name} title={name} onClose={() => setOpen((o) => o.filter((n) => n !== name))}>
          <button type="button" onClick={() => setOpen(["First", "Second"])}>
            More of {name}
          </button>
          <button type="button" onClick={() => setOpen(["Other"])}>
            Replace {name}
          </button>
        </Sheet>
      ))}
    </>
  );
}
const settle = () => act(() => new Promise((done) => setTimeout(done, 60)));
const titles = () => screen.queryAllByRole("heading").map((h) => h.textContent);

test("back closes only the card on top, and keeps the page", async () => {
  render(<Page />);
  fireEvent.click(screen.getByText("Open"));
  await settle();
  fireEvent.click(screen.getByText("More of First"));
  await settle();
  expect(titles()).toEqual(["First", "Second"]);
  window.history.back();
  await settle();
  expect(titles()).toEqual(["First"]);
  window.history.back();
  await settle();
  expect(titles()).toEqual([]);
  expect(window.location.pathname).toBe("/transactions");
  expect(window.history.state).toEqual({ idx: 3 });
});

test("closing with the cross leaves no extra step for back", async () => {
  render(<Page />);
  fireEvent.click(screen.getByText("Open"));
  await settle();
  fireEvent.click(screen.getByRole("button", { name: /Close|Sluiten/ }));
  await settle();
  expect(window.history.state).toEqual({ idx: 3 });
});

test("a card that is replaced by another stays open", async () => {
  render(<Page />);
  fireEvent.click(screen.getByText("Open"));
  await settle();
  fireEvent.click(screen.getByText("Replace First"));
  await settle();
  expect(titles()).toEqual(["Other"]);
  window.history.back();
  await settle();
  expect(titles()).toEqual([]);
  expect(window.history.state).toEqual({ idx: 3 });
});

import { type RefObject, useEffect, useRef } from "react";

// --- Back closes a card -----------------------------------------------------

/** Open cards, the top one last. While any is open the browser history has one extra step,
 *  so that going back closes a card instead of leaving the page. */
const open: { close: () => void }[] = [];
let watching = false;

const hasStep = () => Boolean(window.history.state?.sheet);

/** Runs a moment later, so a card that replaces another does not go back and forth. */
function syncHistory() {
  setTimeout(() => {
    if (open.length && !hasStep()) {
      window.history.pushState({ ...window.history.state, sheet: true }, "");
    } else if (!open.length && hasStep()) {
      window.history.back();
    }
  });
}

function onBack() {
  if (!open.length || hasStep()) return;
  open.at(-1)?.close();
  syncHistory(); // another card can still be open below it
}

function useBackToClose(close: () => void) {
  const latest = useRef(close);
  useEffect(() => {
    latest.current = close;
  });
  useEffect(() => {
    if (!watching) window.addEventListener("popstate", onBack);
    watching = true;
    const card = { close: () => latest.current() };
    open.push(card);
    syncHistory();
    return () => {
      open.splice(open.indexOf(card), 1);
      syncHistory();
    };
  }, []);
}

// --- Swiping down closes a card ---------------------------------------------

const FLICK = 0.4; // pixels per millisecond
const RECENT_MS = 100;
const CLOSE_MS = 200;

function useSwipeToClose(ref: RefObject<HTMLDialogElement | null>, close: () => void) {
  const latest = useRef(close);
  useEffect(() => {
    latest.current = close;
  });
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    let start = { x: 0, y: 0 };
    let trail: { y: number; time: number }[] = []; // the last moment of the movement
    let mode: "undecided" | "card" | "browser" = "browser";
    let closing: ReturnType<typeof setTimeout> | undefined;

    const move = (distance: number) => {
      dialog.style.transform = distance ? `translateY(${distance}px)` : "";
      const height = dialog.offsetHeight || window.innerHeight;
      dialog.style.setProperty("--shade", String(1 - Math.min(distance / height, 1)));
    };
    const settle = () => {
      dialog.style.transition = "";
      move(0);
    };

    const onStart = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (closing || !touch) return;
      // A card on top of this one sits inside it, and handles its own swipes.
      if ((event.target as Element).closest("dialog") !== dialog) return;
      if (event.touches.length > 1) {
        if (mode === "card") settle();
        mode = "browser"; // zooming
        return;
      }
      start = { x: touch.clientX, y: touch.clientY };
      trail = [{ y: touch.clientY, time: performance.now() }];
      mode = "undecided";
    };

    const onMove = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!touch || mode === "browser") return;
      const down = touch.clientY - start.y;
      if (mode === "undecided") {
        if (!down && touch.clientX === start.x) return;
        if (Math.abs(touch.clientX - start.x) > Math.abs(down)) {
          mode = "browser";
          return;
        }
        const field = (event.target as Element).closest("textarea, input[type=range]");
        if (field && (field.scrollHeight > field.clientHeight || field.matches("input"))) {
          mode = "browser";
          return;
        }
        if (down > 0 && dialog.scrollTop <= 0) {
          mode = "card";
          dialog.style.transition = "none";
        } else {
          const atEnd = dialog.scrollTop + dialog.clientHeight >= dialog.scrollHeight - 1;
          // Nothing left to scroll here: otherwise the page behind would move.
          if (down < 0 && atEnd && event.cancelable) event.preventDefault();
          else mode = "browser";
          return;
        }
      }
      if (event.cancelable) event.preventDefault();
      const now = performance.now();
      trail = [...trail.filter((p) => now - p.time < RECENT_MS), { y: touch.clientY, time: now }];
      move(Math.max(down, 0));
    };

    const onEnd = () => {
      if (mode !== "card") return;
      mode = "browser";
      const now = performance.now();
      const last = trail.at(-1)!;
      const first = trail.find((p) => now - p.time < RECENT_MS); // none when held still
      const speed = first ? (last.y - first.y) / Math.max(now - first.time, 1) : 0;
      const distance = last.y - start.y;
      const far = distance > Math.min(140, (dialog.offsetHeight || window.innerHeight) * 0.3);
      if (!far && !(speed > FLICK && distance > 24)) return settle();
      dialog.style.transition = `transform ${CLOSE_MS}ms ease-out`;
      move(dialog.offsetHeight || window.innerHeight);
      closing = setTimeout(() => {
        closing = undefined;
        latest.current();
        settle(); // for a card that stays, such as one that is still saving
      }, CLOSE_MS);
    };
    const onCancel = () => {
      if (mode === "card") settle();
      mode = "browser";
    };

    dialog.addEventListener("touchstart", onStart, { passive: true });
    dialog.addEventListener("touchmove", onMove, { passive: false });
    dialog.addEventListener("touchend", onEnd);
    dialog.addEventListener("touchcancel", onCancel);
    return () => {
      clearTimeout(closing);
      dialog.removeEventListener("touchstart", onStart);
      dialog.removeEventListener("touchmove", onMove);
      dialog.removeEventListener("touchend", onEnd);
      dialog.removeEventListener("touchcancel", onCancel);
    };
  }, [ref]);
}

export function useSheetGestures(ref: RefObject<HTMLDialogElement | null>, close: () => void) {
  useBackToClose(close);
  useSwipeToClose(ref, close);
}

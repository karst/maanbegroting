import { expect, test } from "vitest";
import { shiftPeriod } from "./dates";

test("moves across years", () => {
  expect(shiftPeriod("2026-01", -1)).toBe("2025-12");
  expect(shiftPeriod("2025-12", 1)).toBe("2026-01");
  expect(shiftPeriod("2026-03", -14)).toBe("2025-01");
});

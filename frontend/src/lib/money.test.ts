import { expect, test } from "vitest";
import { centsToInput, formatCents, parseCents, parseTariff, tariffToInput } from "./money";

test.each([
  ["12,34", 1234],
  ["12.34", 1234],
  ["1.234,56", 123456],
  ["1,234.56", 123456],
  ["€ 5", 500],
  ["0,1", 10],
  ["1.234", 123400],
  ["19,99", 1999],
  ["-3,50", -350],
])("reads %s as %i cents", (text, cents) => {
  expect(parseCents(text)).toBe(cents);
});

test.each(["", "abc", "1,2,3", "12,345,6", "1e5"])("refuses %s", (text) => {
  expect(parseCents(text)).toBeNull();
});

test("what is put in an input reads back as the same amount", () => {
  for (const cents of [0, 5, 1999, 123456789, -350]) {
    expect(parseCents(centsToInput(cents, "nl"))).toBe(cents);
    expect(parseCents(centsToInput(cents, "en"))).toBe(cents);
  }
});

test("shows euros the Dutch and the English way", () => {
  expect(formatCents(123456, "nl").replace(/\s/g, " ")).toBe("€ 1.234,56");
  expect(formatCents(123456, "en")).toBe("€1,234.56");
  expect(formatCents(123456, "en", { whole: true })).toBe("€1,235");
});

test("nothing is shown as zero, never as minus zero", () => {
  expect(formatCents(-0, "en")).toBe("€0.00");
});

test("tariffs keep more decimals than cents", () => {
  expect(parseTariff("0,25347")).toBe(253470);
  expect(parseTariff("€ 1.4")).toBe(1400000);
  expect(parseTariff("-0,02")).toBe(-20000);
  expect([parseTariff(""), parseTariff("a"), parseTariff("1.234,5")]).toEqual([null, null, null]);
  expect(tariffToInput(253470, "nl")).toBe("0,25347");
  expect(tariffToInput(1400000, "en")).toBe("1.40");
});

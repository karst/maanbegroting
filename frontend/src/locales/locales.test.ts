import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";
import en from "./en.json";
import nl from "./nl.json";

type Tree = { [key: string]: string | Tree };

function flatten(tree: Tree, prefix = ""): Record<string, string> {
  return Object.fromEntries(
    Object.entries(tree).flatMap(([key, value]) =>
      typeof value === "string"
        ? [[prefix + key, value]]
        : Object.entries(flatten(value, `${prefix}${key}.`)),
    ),
  );
}

const dutch = flatten(nl);
const english = flatten(en);

test("both languages have the same texts with the same placeholders", () => {
  expect(Object.keys(english).sort()).toEqual(Object.keys(dutch).sort());
  const holes = (text = "") => (text.match(/{{\w+}}/g) ?? []).sort();
  for (const key of Object.keys(dutch)) expect(holes(english[key]), key).toEqual(holes(dutch[key]));
});

test("every text the code asks for exists", () => {
  const files = readdirSync("src", { recursive: true, encoding: "utf8" }).filter(
    (f) => f.endsWith(".tsx") && !f.includes(".test."),
  );
  const missing = files.flatMap((file) =>
    [...readFileSync(join("src", file), "utf8").matchAll(/\bt\(\s*"([\w.]+)"/g)]
      .map((m) => m[1]!)
      .filter((key) => !(key in dutch) && !(`${key}_other` in dutch))
      .map((key) => `${file}: ${key}`),
  );
  expect(missing).toEqual([]);
});

// @vitest-environment node
// A column name or chart title must wrap by words, not one letter per line, when
// the Insights Assistant takes 380px of a laptop screen. Layout cannot be
// measured in a unit test, so this pins the rules that were checked in a browser.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

const css = readFileSync(fileURLToPath(new URL("../../src/styles.css", import.meta.url)), "utf8");
const rule = (selector: string) => css.split("\n").find((line) => line.startsWith(`${selector} {`)) ?? "";

it("lets the card heading and the column heading wrap", () => {
  expect(rule(".ai-card-heading")).toContain("flex-wrap: wrap");
  expect(rule(".ai-chart-title")).toContain("flex: 1 1 220px");
  expect(rule(".ai-column-heading")).toContain("flex-wrap: wrap");
  expect(rule(".ai-column-heading strong")).not.toContain("anywhere");
});

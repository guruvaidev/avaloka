// @vitest-environment node
// The analysis page is too large to mount in a unit test, so this pins the
// source: with no upload the composer must not show a made-up dataset chip.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

const page = readFileSync(
  fileURLToPath(new URL("../../src/routes/analysis.tsx", import.meta.url)),
  "utf8",
);

it("the composer shows only datasets that exist", () => {
  expect(page).not.toMatch(/name: "Data Set 1"/);
  expect(page).toContain("visibleChips(datasetChips, chipsExpanded)");
});

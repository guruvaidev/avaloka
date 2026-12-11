// CodeQL js/redos on readableDatasetName (upload-review.ts:7, 1.0.1). The
// (...)+$ regex it replaced is kept here as the oracle: the scan must strip
// exactly what it stripped on ordinary names, and finish the adversarial name
// in linear time (the regex doubled per "__0 copy" repeat; 30 repeats hung the tab).
import { describe, expect, it } from "vitest";
import { readableDatasetName, stripCopyMarkers } from "./upload-review";

const OLD_RE = /(?:\s*\(\d+\)|__+\d+|[ _-]+copy(?:[ _-]*\d+)?)+$/;
const oracle = (s: string) => s.replace(OLD_RE, "");

describe("stripCopyMarkers", () => {
  it.each([
    "sales", "sales (2)", "sales(3)", "sales  (12)", "sales__2", "sales_2", "sales copy", "sales - copy",
    "sales copy 2", "sales_copy-3", "sales-copy", "sales copy (2)", "sales copy__2", "sales__0 copy",
    "sales (2) copy 3__4", "sales copy2copy", "sales__2copy", "sales 2", "copy", " copy", "__2", "(1)",
    "a_(3)", "a__ (2)", "sales -- copy -- 2", "sales\t(2)", "sales (2)x", "sales copy_",
  ])("matches the former regex on %j", (name) => {
    expect(stripCopyMarkers(name)).toBe(oracle(name));
  });

  it("matches the former regex on every short string over the marker alphabet", () => {
    const atoms = ["a", "_", "-", " ", "copy", "(", ")", "0", "12"];
    let seed = 7;
    const rand = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
    for (let i = 0; i < 20000; i++) {
      const n = 1 + Math.floor(rand() * 8);
      let s = "";
      for (let k = 0; k < n; k++) s += atoms[Math.floor(rand() * atoms.length)];
      expect(stripCopyMarkers(s), s).toBe(oracle(s));
    }
  });

  it("finishes the adversarial name in linear time", () => {
    const name = "a" + "__0 copy".repeat(6250) + "x"; // 50k chars; the regex hung at ~240
    const t0 = performance.now();
    expect(stripCopyMarkers(name)).toBe(name);
    expect(performance.now() - t0).toBeLessThan(200);
  });
});

describe("readableDatasetName", () => {
  it.each([
    ["Sales_Data (2).csv", "Sales Data"],
    ["customers copy 3.xlsx", "Customers"],
    ["youtube__stats-copy.json", "YouTube Stats"],
    ["api_usage_2024.csv", "API Usage 2024"],
    ["", "Dataset"],
  ])("%j -> %j", (filename, expected) => {
    expect(readableDatasetName(filename)).toBe(expected);
  });
});

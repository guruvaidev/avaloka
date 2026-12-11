import { describe, expect, it } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { MCP_API_TARGET, MCP_CALLS, MCP_TOOL_TARGET } from "@/lib/api/mcp-config";

// What the browser sends to the same-origin proxy, read off the source: main
// backend calls name no upstream, and the MCP allow-list is exactly the set of
// MCP calls the app makes.
function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) && !/\.test\./.test(name) ? [path] : [];
  });
}
const files = sources("src").map((path) => ({ path, text: readFileSync(path, "utf8") }));
const PROXY = join("src", "routes", "api", "public", "backend-proxy.ts");

describe("browser calls through the backend proxy", () => {
  it("only mcpProxyFetch names an upstream, and it names a target", () => {
    const setting = files
      .filter((f) => f.path !== PROXY)
      .flatMap((f) =>
        f.text
          .split("\n")
          .filter((line) => /["']X-Backend-Base["']/.test(line))
          .map((line) => `${f.path}: ${line.trim()}`),
      );
    expect(setting).toEqual([
      `${join("src", "lib", "api", "backendApi.ts")}: headers.set("X-Backend-Base", target);`,
    ]);
  });

  it("the allow-list is exactly the MCP calls the app makes", () => {
    const targets: Record<string, string> = { MCP_API_TARGET, MCP_TOOL_TARGET };
    const call = /(?<!function )mcpProxyFetch\(\s*(\w+),\s*"([^"]+)",\s*\{\s*method:\s*"(\w+)"/g;
    const made = new Set<string>();
    let mentions = 0;
    for (const f of files) {
      mentions += f.text.match(/(?<!function )mcpProxyFetch\(/g)?.length ?? 0;
      for (const [, name, path, method] of f.text.matchAll(call)) {
        made.add(`${targets[name]} ${method} ${path}`);
      }
    }
    expect(mentions).toBe(3);
    const allowed = Object.entries(MCP_CALLS).flatMap(([t, calls]) =>
      calls.map((c) => `${t} ${c}`),
    );
    expect([...made].sort()).toEqual(allowed.sort());
  });
});

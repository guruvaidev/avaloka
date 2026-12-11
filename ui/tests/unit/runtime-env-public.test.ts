import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";

// The page carries only what the browser needs. In-cluster addresses stay in the
// UI server's environment.
const SERVER = {
  API_BASE: "http://api.cluster.test:9000",
  SUPABASE_INCLUSTER_URL: "http://supabase-kong.cluster.test:8000",
  MCP_API_BASE: "http://onboard.cluster.test:8081",
  MCP_TOOL_BASE: "http://mcp.cluster.test:8010",
  PUBLIC_API_BASE: "https://api.example.test",
  SUPABASE_URL: "https://supabase.example.test",
};

beforeEach(() => {
  vi.resetModules();
  window.__ENV__ = { ...SERVER };
});
afterEach(() => {
  delete window.__ENV__;
});

describe("the env published into the page", () => {
  it("never carries an in-cluster address, whichever way the shell is fed", async () => {
    const env = await import("@/lib/runtime-env");
    expect(env.getRuntimeEnv().API_BASE).toBe(SERVER.API_BASE);
    const fromLoader = env.getPublicRuntimeEnv();
    for (const key of env.SERVER_ONLY_KEYS) expect(fromLoader[key]).toBe("");
    for (const script of [
      env.publicEnvScript(fromLoader),
      env.publicEnvScript(env.getRuntimeEnv()),
    ]) {
      expect(script).not.toContain("cluster.test");
      expect(script).toContain(SERVER.PUBLIC_API_BASE);
      expect(script).toContain(SERVER.SUPABASE_URL);
    }
  });

  it("escapes markup in values", async () => {
    const env = await import("@/lib/runtime-env");
    expect(env.publicEnvScript({ SUPABASE_URL: "</script><b>" })).not.toContain("</script>");
  });

  // The loader's result is serialised into the document as well as the script
  // tag, so the root route has to filter in the server function itself.
  it("is what the root route loads and prints", () => {
    const root = readFileSync("src/routes/__root.tsx", "utf8");
    expect(root).toContain("handler(() => getPublicRuntimeEnv())");
    expect(root).toContain("publicEnvScript(env)");
    expect(root).not.toMatch(/\bgetRuntimeEnv\(\)/);
  });
});

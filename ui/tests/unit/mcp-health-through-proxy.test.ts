import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The connections health check end to end: the browser's backendApi, holding
// only what the page carries, through the real proxy handler running on the
// server's environment. The browser never learns an MCP address.
vi.mock("@/integrations/supabase/client", () => ({ supabase: {} }));
vi.mock("@/integrations/supabase/external-client", () => ({ supabase: {} }));

const TOOL = "http://mcp.cluster.test:8010";
const ONBOARD = "http://onboard.cluster.test:8081";

let upstream: string[];

/** Load server and browser with the given server environment. */
async function install(serverEnv: Record<string, string>) {
  vi.resetModules();
  for (const [k, v] of Object.entries(serverEnv)) vi.stubEnv(k, v);

  // What the server renders into the page, from its own environment.
  window.__ENV__ = { ...serverEnv };
  const env = await import("@/lib/runtime-env");
  const script = env.publicEnvScript(env.getRuntimeEnv());
  window.__ENV__ = JSON.parse(script.slice("window.__ENV__=".length));

  // The browser's modules, loaded against the page's env.
  vi.resetModules();
  const { backendApi } = await import("@/lib/api/backendApi");
  const { Route } = await import("@/routes/api/public/backend-proxy");
  const GET = (Route.options as any).server.handlers.GET;

  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      if (String(url).endsWith("/api/public/backend-proxy")) {
        return GET({ request: new Request(String(url), init) });
      }
      upstream.push(String(url));
      return new Response(JSON.stringify({ status: "healthy" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return { backendApi, script };
}

beforeEach(() => {
  upstream = [];
});
afterEach(() => {
  delete window.__ENV__;
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("connections health check", () => {
  it("reaches the MCP service without the page carrying any MCP address", async () => {
    const { backendApi, script } = await install({ MCP_TOOL_BASE: TOOL, MCP_API_BASE: ONBOARD });
    expect(script).not.toContain("cluster.test");
    await expect(backendApi.checkMcpHealth()).resolves.toEqual({
      status: "healthy",
      healthy: true,
    });
    expect(upstream).toEqual([`${TOOL}/health`]);
  });

  it("reads not configured, not HTTP 400, when MCP_TOOL_BASE is unset", async () => {
    const { backendApi } = await install({ MCP_TOOL_BASE: "" });
    await expect(backendApi.checkMcpHealth()).resolves.toEqual({
      status: "not configured",
      healthy: false,
    });
    expect(upstream).toEqual([]);
  });
});

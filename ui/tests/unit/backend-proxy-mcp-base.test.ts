import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The same-origin proxy forwards to the main backend, and to the MCP query
// service when a request names it as a logical target ("mcp-tool" in
// X-Backend-Base). The server resolves the address from MCP_TOOL_BASE; a URL
// sent by a caller is never an upstream, and only the health check is forwarded.
const API = "http://api.test:9000";
const TOOL = "http://mcp.test:8010";

type Handler = (ctx: { request: Request }) => Promise<Response>;

async function proxy(method: "GET" | "POST" | "PUT" | "DELETE" = "GET"): Promise<Handler> {
  vi.resetModules();
  vi.doMock("@/lib/api/backend-config", () => ({ BACKEND_API_BASE: API }));
  const { Route } = await import("@/routes/api/public/backend-proxy");
  return (Route.options as any).server.handlers[method] as Handler;
}

async function call(
  path: string,
  target: string | null,
  method: "GET" | "POST" | "PUT" | "DELETE" = "GET",
) {
  const headers: Record<string, string> = { "X-Backend-Path": path };
  if (target !== null) headers["X-Backend-Base"] = target;
  const handler = await proxy(method);
  return handler({
    request: new Request("http://ui.test/api/public/backend-proxy", {
      method,
      headers,
      body: method === "POST" || method === "PUT" ? "{}" : undefined,
    }),
  });
}

let upstream: string[];
beforeEach(() => {
  upstream = [];
  vi.stubEnv("MCP_TOOL_BASE", TOOL);
  vi.stubEnv("MCP_API_BASE", "http://onboard.test:8081");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      upstream.push(String(url));
      return new Response(JSON.stringify({ status: "healthy" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.doUnmock("@/lib/api/backend-config");
});

describe("backend proxy resolves the upstream itself", () => {
  it("forwards GET /health for the mcp-tool target to MCP_TOOL_BASE", async () => {
    vi.stubEnv("MCP_TOOL_BASE", `${TOOL}/`);
    const res = await call("/health", "mcp-tool");
    expect(res.status).toBe(200);
    expect(upstream).toEqual([`${TOOL}/health`]);
  });

  it("uses the chart's default when MCP_TOOL_BASE is empty, and an explicit one wins", async () => {
    vi.stubEnv("MCP_TOOL_BASE_DEFAULT", "http://chart-mcp.test:8010");
    vi.stubEnv("MCP_TOOL_BASE", "");
    expect((await call("/health", "mcp-tool")).status).toBe(200);
    vi.stubEnv("MCP_TOOL_BASE", TOOL);
    await call("/health", "mcp-tool");
    expect(upstream).toEqual(["http://chart-mcp.test:8010/health", `${TOOL}/health`]);
  });

  it("still forwards to the main backend when no target is named", async () => {
    await call("/health", null);
    expect(upstream).toEqual([`${API}/health`]);
  });

  it.each([
    "http://evil.test",
    TOOL,
    "http://onboard.test:8081",
    API,
    "mcp-api",
    "constructor",
    "__proto__",
  ])("refuses %s as a target, and calls nothing", async (target) => {
    const res = await call("/health", target);
    expect(res.status).toBe(400);
    expect(upstream).toEqual([]);
  });

  it.each([
    ["POST", "/call_tool"],
    ["GET", "/connections"],
    ["GET", "/health/../connections"],
    ["GET", "/health?x=1"],
    ["POST", "/health"],
    ["PUT", "/health"],
    ["DELETE", "/health"],
  ] as const)(
    "forwards only the health check to the MCP service, not %s %s",
    async (method, path) => {
      const res = await call(path, "mcp-tool", method);
      expect(res.status).toBe(403);
      expect(upstream).toEqual([]);
    },
  );

  it("says the MCP service is not configured when MCP_TOOL_BASE is unset, and calls nothing", async () => {
    vi.stubEnv("MCP_TOOL_BASE", "");
    const res = await call("/health", "mcp-tool");
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ error: "NOT_CONFIGURED" });
    expect(upstream).toEqual([]);
  });
});

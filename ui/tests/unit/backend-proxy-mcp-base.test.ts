import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The same-origin proxy forwards to the main backend, and to the two MCP
// services when a request names one as a logical target in X-Backend-Base. The
// server resolves each address from its own settings; a URL sent by a caller is
// never an upstream, and only the calls the app makes are forwarded.
const API = "http://api.test:9000";
const TOOL = "http://mcp.test:8010";
const ONBOARD = "http://onboard.test:8081";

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
  vi.stubEnv("MCP_API_BASE", ONBOARD);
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
  it.each([
    ["GET", "/health", "mcp-tool", TOOL],
    ["POST", "/call_tool", "mcp-tool", TOOL],
    ["POST", "/customers/register", "mcp-api", ONBOARD],
  ] as const)(
    "forwards %s %s for %s to the server's own address",
    async (method, path, target, base) => {
      const res = await call(path, target, method);
      expect(res.status).toBe(200);
      expect(upstream).toEqual([`${base}${path}`]);
    },
  );

  it("uses MCP_TOOL_BASE_DEFAULT only when MCP_TOOL_BASE is empty", async () => {
    vi.stubEnv("MCP_TOOL_BASE_DEFAULT", "http://default.test:8010/");
    await call("/health", "mcp-tool");
    vi.stubEnv("MCP_TOOL_BASE", "");
    await call("/health", "mcp-tool");
    expect(upstream).toEqual([`${TOOL}/health`, "http://default.test:8010/health"]);
  });

  it("still forwards to the main backend when no target is named", async () => {
    await call("/health", null);
    expect(upstream).toEqual([`${API}/health`]);
  });

  it.each(["http://evil.test", TOOL, ONBOARD, API, "mcp", "constructor", "__proto__"])(
    "refuses %s as a target, and calls nothing",
    async (target) => {
      const res = await call("/health", target);
      expect(res.status).toBe(400);
      expect(upstream).toEqual([]);
    },
  );

  it.each([
    ["mcp-tool", "GET", "/connections"],
    ["mcp-tool", "POST", "/connect"],
    ["mcp-tool", "POST", "/admin/customers"],
    ["mcp-tool", "POST", "/customers/register"],
    ["mcp-tool", "GET", "/call_tool"],
    ["mcp-tool", "POST", "/health"],
    ["mcp-tool", "GET", "/health/../connections"],
    ["mcp-tool", "GET", "/health?x=1"],
    ["mcp-tool", "DELETE", "/health"],
    ["mcp-api", "GET", "/customers"],
    ["mcp-api", "DELETE", "/customers/acme"],
    ["mcp-api", "PUT", "/customers/register"],
    ["mcp-api", "POST", "/call_tool"],
    ["mcp-api", "POST", "/customers/register/../../admin/customers"],
  ] as const)("does not forward %s %s %s", async (target, method, path) => {
    const res = await call(path, target, method);
    expect(res.status).toBe(403);
    expect(upstream).toEqual([]);
  });

  it.each([
    ["mcp-tool", "GET", "/health"],
    ["mcp-api", "POST", "/customers/register"],
  ] as const)(
    "says %s is not configured when unset, and calls nothing",
    async (target, method, path) => {
      vi.stubEnv("MCP_TOOL_BASE", "");
      vi.stubEnv("MCP_API_BASE", "");
      const res = await call(path, target, method);
      expect(res.status).toBe(503);
      expect(await res.json()).toEqual({
        error: "NOT_CONFIGURED",
        detail: "The database service is not configured on this server.",
      });
      expect(upstream).toEqual([]);
    },
  );
});

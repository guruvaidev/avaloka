import { createFileRoute } from "@tanstack/react-router";

import { BACKEND_API_BASE } from "@/lib/api/backend-config";
import { MCP_API_TARGET, MCP_CALLS, MCP_TOOL_TARGET } from "@/lib/api/mcp-config";

const DEFAULT_API_BASE = BACKEND_API_BASE;

const normBase = (u?: string | null) => (u ?? "").trim().replace(/\/+$/, "");

/**
 * Besides the main backend, the proxy reaches the two MCP services, which a
 * request names as a logical target in X-Backend-Base (lib/api/mcp-config.ts).
 * The address is this server's own setting; a URL sent by the caller is never
 * an upstream, so the proxy cannot be pointed at an arbitrary host, and only the
 * calls in MCP_CALLS are forwarded.
 */
const TARGET_BASE: Record<string, () => string | undefined> = {
  [MCP_API_TARGET]: () => process.env.MCP_API_BASE,
  // The chart passes its default in a second variable: a UI image from before
  // this one does not read it, so it cannot publish or open up that address.
  [MCP_TOOL_TARGET]: () => process.env.MCP_TOOL_BASE || process.env.MCP_TOOL_BASE_DEFAULT,
};

/** The upstream for this request, or why there is none. */
function resolveBase(
  target: string | null,
  method: string,
  path: string,
): { base: string } | { error: string; detail?: string; status: number } {
  const name = (target ?? "").trim();
  if (!name) return { base: normBase(DEFAULT_API_BASE) };
  if (!Object.hasOwn(TARGET_BASE, name))
    return { error: "X-Backend-Base is not a known target", status: 400 };
  if (!MCP_CALLS[name].includes(`${method} ${path}`))
    return { error: "Call not allowed on this target", status: 403 };
  const base = normBase(TARGET_BASE[name]());
  if (base) return { base };
  return {
    error: "NOT_CONFIGURED",
    detail: "The database service is not configured on this server.",
    status: 503,
  };
}

// Maximum time we wait on the upstream backend before returning the
// structured fallback body. Raised to the platform maximum (~10 min).
const UPSTREAM_TIMEOUT_MS = 600_000;

const CORS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
  "Access-Control-Allow-Headers":
    "Content-Type, Authorization, X-Avaloka-Session, X-Backend-Path, X-Backend-Base",
  "Access-Control-Max-Age": "86400",
};

function jsonError(message: string, status: number, detail?: string) {
  return new Response(JSON.stringify({ error: message, detail }), {
    status,
    headers: { "Content-Type": "application/json", ...CORS },
  });
}

async function forward(request: Request, method: string) {
  let targetUrl = "";
  try {
    const path = request.headers.get("x-backend-path");
    if (!path || !path.startsWith("/")) {
      console.error({
        proxyStage: "early-return",
        method,
        requestedPath: path,
        error: "Missing or invalid X-Backend-Path header",
      });
      return jsonError("Missing or invalid X-Backend-Path header", 400);
    }
    // Was always DEFAULT_API_BASE, so MCP calls (e.g. /customers/register)
    // went to the main backend and came back 404 Not Found.
    const resolved = resolveBase(request.headers.get("x-backend-base"), method, path);
    if ("error" in resolved) {
      // Fail loudly rather than silently sending an MCP call to the main backend
      // (which answered 404 and hid a missing MCP_API_BASE / MCP_TOOL_BASE).
      console.error({
        proxyStage: "early-return",
        method,
        requestedPath: path,
        error: resolved.error,
      });
      return jsonError(resolved.error, resolved.status, resolved.detail);
    }
    const { base } = resolved;

    const headers: Record<string, string> = {};
    const auth = request.headers.get("authorization");
    if (auth) headers["Authorization"] = auth;
    const session = request.headers.get("x-avaloka-session");
    if (session) headers["X-Avaloka-Session"] = session;
    // Forward content-type as-is (preserves multipart boundary for uploads)
    const ct = request.headers.get("content-type");
    if (ct) headers["Content-Type"] = ct;

    const body =
      method === "GET" || method === "DELETE" || method === "HEAD"
        ? undefined
        : await request.arrayBuffer();

    targetUrl = `${base}${path}`;
    // Log request metadata only. Never log the body: it can carry user
    // prompts, pasted data and connection credentials.
    console.log({
      proxyStage: "incoming",
      method,
      requestedPath: path,
      upstreamBaseUrl: base,
      contentType: ct ?? null,
      bodyBytes: body?.byteLength ?? 0,
    });

    const upstream = await fetch(targetUrl, {
      method,
      headers,
      body,
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });
    console.log({ proxyStage: "upstream-response", targetUrl, status: upstream.status });
    const buf = await upstream.arrayBuffer();

    const respHeaders = new Headers(CORS);
    const upstreamCt = upstream.headers.get("content-type");
    if (upstreamCt) respHeaders.set("Content-Type", upstreamCt);

    return new Response(buf, { status: upstream.status, headers: respHeaders });
  } catch (err: any) {
    // Covers both an upstream timeout and an unreachable backend (no /health
    // pre-check: it cost an extra round-trip plus a LangGraph probe per call).
    const timedOut = err?.name === "TimeoutError" || err?.name === "AbortError";
    console.error({ proxyStage: "forwarding-error", targetUrl, error: String(err) });
    return new Response(
      JSON.stringify({
        error: timedOut ? "UPSTREAM_TIMEOUT" : "SERVICE_UNAVAILABLE",
        fallback: true,
        // Generic on purpose: the error text names the upstream URL and stack
        // (logged above), which a browser caller has no business seeing.
        message: timedOut
          ? "The analysis backend took too long to respond. Please try again."
          : "The analysis backend could not be reached. Please try again.",
      }),
      { status: 200, headers: { "Content-Type": "application/json", ...CORS } },
    );
  }
}

export const Route = createFileRoute("/api/public/backend-proxy")({
  server: {
    handlers: {
      OPTIONS: async () => new Response(null, { status: 204, headers: CORS }),
      GET: async ({ request }) => forward(request, "GET"),
      POST: async ({ request }) => forward(request, "POST"),
      PUT: async ({ request }) => forward(request, "PUT"),
      DELETE: async ({ request }) => forward(request, "DELETE"),
    },
  },
});
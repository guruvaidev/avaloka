/**
 * The MCP query service (tool server, GET /health and /call_tool) as the
 * browser names it in X-Backend-Base. A name, not an address: the UI server
 * resolves it from its own MCP_TOOL_BASE (routes/api/public/backend-proxy.ts),
 * so the in-cluster address never reaches the page.
 */
export const MCP_TOOL_TARGET = "mcp-tool";

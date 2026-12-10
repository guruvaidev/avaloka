/**
 * The MCP services as the browser names them in X-Backend-Base: names, not
 * addresses. The UI server resolves each from its own environment
 * (routes/api/public/backend-proxy.ts), so no in-cluster address reaches the page.
 *  - mcp-api  : onboarding/registration service (server: MCP_API_BASE)
 *  - mcp-tool : MCP tool server (server: MCP_TOOL_BASE)
 */
export const MCP_API_TARGET = "mcp-api";
export const MCP_TOOL_TARGET = "mcp-tool";

/**
 * Every call the app makes to those services, and nothing else: the proxy
 * forwards exactly these method + path pairs.
 */
export const MCP_CALLS: Record<string, readonly string[]> = {
  // Saving a new database connection (DatabaseConnectModal).
  [MCP_API_TARGET]: ["POST /customers/register"],
  [MCP_TOOL_TARGET]: [
    // The connections pill (backendApi.checkMcpHealth).
    "GET /health",
    // List tables / describe table (DatabaseQueryModal); the server
    // authenticates each call by the connection's api_key.
    "POST /call_tool",
  ],
};

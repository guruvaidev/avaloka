import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// The cURL and Python snippets are run outside the browser, so they may name
// only an address the operator declared as callable (PUBLIC_API_BASE) -- never
// the UI server's API_BASE, nor its 127.0.0.1 fallback.
vi.mock("@tanstack/react-router", () => ({
  Link: ({ children }: { children: unknown }) => <a>{children as never}</a>,
  useNavigate: () => vi.fn(),
}));
vi.mock("@/lib/api/backendApi", () => ({
  getAccessToken: async () => "t",
  proxyFetch: async () => new Response(JSON.stringify({ models: [] }), { status: 200 }),
}));

async function snippets(pageEnv: Record<string, string>) {
  vi.resetModules();
  window.__ENV__ = pageEnv;
  const { InferenceWorkspace } = await import("@/components/inference/InferenceWorkspace");
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <InferenceWorkspace runId="run1" />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "API" }));
  const [curl, python] = [...document.querySelectorAll("pre")].map((p) => p.textContent ?? "");
  return { curl, python, sheet: screen.getByRole("dialog").textContent ?? "" };
}

afterEach(() => {
  delete window.__ENV__;
});

describe("inference API snippets", () => {
  it("name the declared public API address", async () => {
    const { curl, python, sheet } = await snippets({
      PUBLIC_API_BASE: "https://api.example.test/avaloka/",
    });
    const url = "https://api.example.test/avaloka/api/models/run1/inference";
    expect(curl).toContain(`curl -X POST '${url}'`);
    expect(python).toContain(`"${url}"`);
    expect(sheet).not.toContain("<YOUR_API_URL>");
  });

  it("show a placeholder and say why when none is declared", async () => {
    const { curl, python, sheet } = await snippets({});
    for (const code of [curl, python]) {
      expect(code).toContain("<YOUR_API_URL>/api/models/run1/inference");
      expect(code).not.toContain("127.0.0.1");
    }
    expect(sheet).toContain("PUBLIC_API_BASE");
  });

  it.each([
    "api:9000",
    "ftp://files.example.test",
    "http://user:pw@api.example.test",
    "https://a.test/'x",
  ])("treat %s as undeclared", async (value) => {
    const { curl } = await snippets({ PUBLIC_API_BASE: value });
    expect(curl).toContain("'<YOUR_API_URL>/api/models/run1/inference'");
  });
});

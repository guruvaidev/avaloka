// The swarm console gate as the UI reads it: the capabilities document decides
// (open in every edition since 2026-11-28, so `open` is what a live API says),
// a missing or failed answer closes the door, and a direct hit on /swarm or
// /agent-trace while an API says closed shows the gate copy instead of the page.
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => <a href={to}>{children}</a>,
}));

import { SwarmConsoleGate } from "@/components/agent-trace/SwarmConsoleGate";
import { consoleMessage, consoleState, isConsoleGateError } from "@/lib/agent-trace/console-gate";

const open = {
  features: {
    swarm: { enabled: true, limits: { max_clones_per_mission: 2 } },
    swarm_console: { enabled: true, reason: "open", page: "/swarm", message: "The live swarm console is available in every edition. Swarm on the free open-source edition: up to 2 clones per mission, run locally." },
  },
};
// No edition answers this today; the UI still honours an API that does.
const closed = {
  features: {
    swarm: { enabled: true, limits: { max_clones_per_mission: 2 } },
    swarm_console: { enabled: false, reason: "commercial", page: "/swarm", message: "The live swarm console is closed on this server." },
  },
};

describe("consoleState", () => {
  it("is open only when the API says enabled", () => {
    expect(consoleState(open)).toBe("open");
    expect(consoleState(closed)).toBe("closed");
  });
  it("treats a document without the block as closed (an older API, or no edition)", () => {
    expect(consoleState({ features: {} })).toBe("closed");
    expect(consoleState(null)).toBe("closed");
  });
  it("uses the API's own line for the gate copy, and names no edition without one", () => {
    expect(consoleMessage(closed)).toBe("The live swarm console is closed on this server.");
    expect(consoleMessage(open)).toMatch(/every edition/);
    expect(consoleMessage(null)).toMatch(/not available here/);
    expect(consoleMessage(null)).not.toMatch(/Professional/);
  });
  it("recognises the gate's 403 and not a route's 404", () => {
    expect(isConsoleGateError({ status: 403, code: "swarm_console_unavailable" })).toBe(true);
    expect(isConsoleGateError({ status: 404 })).toBe(false);
  });
});

describe("SwarmConsoleGate", () => {
  it("renders the page when the API says the console is open (every edition)", async () => {
    const api = { getCapabilities: vi.fn(async () => open) };
    render(
      <SwarmConsoleGate api={api}>
        <p>the live page</p>
      </SwarmConsoleGate>,
    );
    await waitFor(() => expect(screen.getByText("the live page")).toBeTruthy());
    expect(screen.queryByTestId("swarm-console-gate")).toBeNull();
  });

  it("shows the gate copy, never the page, when an API says the console is closed", async () => {
    const api = { getCapabilities: vi.fn(async () => closed) };
    render(
      <SwarmConsoleGate api={api} aid="a-1" title="Swarm">
        <p>the live page</p>
      </SwarmConsoleGate>,
    );
    await waitFor(() => expect(screen.getByTestId("swarm-console-gate")).toBeTruthy());
    expect(screen.queryByText("the live page")).toBeNull();
    expect(screen.getByText("The live swarm console is closed on this server.")).toBeTruthy();
    expect(screen.getByText("Back to analysis")).toBeTruthy();
  });

  it("closes the door when the capabilities call fails", async () => {
    const api = { getCapabilities: vi.fn(async () => { throw new Error("offline"); }) };
    render(
      <SwarmConsoleGate api={api}>
        <p>the live page</p>
      </SwarmConsoleGate>,
    );
    await waitFor(() => expect(screen.getByTestId("swarm-console-gate")).toBeTruthy());
    expect(screen.queryByText("the live page")).toBeNull();
  });
});

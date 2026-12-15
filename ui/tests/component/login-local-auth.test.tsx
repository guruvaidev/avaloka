// The sign-in page in local auth mode asks no server function that needs a
// Supabase admin key (there is none), so the console stays clean after sign-in.
import { render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const called: string[] = [];
const mode = { local: true };
const navigate = vi.fn();

vi.mock("@tanstack/react-start", () => ({
  useServerFn: (fn: { id: string }) => async () => {
    called.push(fn.id);
    return fn.id === "checkMyAccountActive" ? { active: true } : { isAdmin: false };
  },
}));
vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (options: unknown) => ({ options }),
  useNavigate: () => navigate,
}));
vi.mock("@tanstack/react-query", () => ({ useQueryClient: () => ({ setQueryData: vi.fn() }) }));
vi.mock("@/integrations/supabase/config", () => ({ isLocalAuth: () => mode.local }));
vi.mock("@/integrations/supabase/client", () => ({
  supabase: {
    auth: {
      getSession: vi.fn(async () => ({
        data: { session: { access_token: "t", user: { email: "u@avaloka.local" } } },
      })),
      getUser: vi.fn(async () => ({ data: { user: { id: "u1" } } })),
      onAuthStateChange: () => ({ data: { subscription: { unsubscribe: vi.fn() } } }),
    },
  },
}));
vi.mock("@/lib/admin-login.functions", () => ({
  checkMyAccountActive: { id: "checkMyAccountActive" },
  sendLoginMagicLink: { id: "sendLoginMagicLink" },
}));
vi.mock("@/lib/configurations.functions", () => ({
  acceptAppUserInvite: { id: "acceptAppUserInvite" },
  claimPendingProfessionalTeamInvitations: { id: "claimTeamInvites" },
}));
vi.mock("@/lib/plan.functions", () => ({ getMyActivePlan: { id: "getMyActivePlan" } }));
vi.mock("@/lib/support-tickets.functions", () => ({
  amISupportAdmin: { id: "amISupportAdmin" },
}));
vi.mock("@/lib/use-active-plan", () => ({ ACTIVE_PLAN_KEY: () => ["plan"] }));
vi.mock("@/components/brand/Logomark", () => ({ Logomark: () => null }));

import { Route } from "@/routes/index";

const ADMIN_KEY_CALLS = [
  "checkMyAccountActive",
  "acceptAppUserInvite",
  "claimTeamInvites",
  "getMyActivePlan",
];

async function signIn() {
  const Page = (Route as unknown as { options: { component: () => JSX.Element } }).options
    .component;
  render(<Page />);
  await waitFor(() => expect(navigate).toHaveBeenCalled());
}

afterEach(() => {
  called.length = 0;
  navigate.mockClear();
});

describe("sign-in and the Supabase admin key", () => {
  it("local auth: no account, invitation or plan call, and the user still gets in", async () => {
    mode.local = true;
    await signIn();
    expect(called.filter((c) => ADMIN_KEY_CALLS.includes(c))).toEqual([]);
    expect(navigate).toHaveBeenCalledWith({ to: "/proanalysis", replace: true });
  });

  it("Supabase sign-in still makes them", async () => {
    mode.local = false;
    await signIn();
    expect(called).toEqual(expect.arrayContaining(ADMIN_KEY_CALLS));
  });
});

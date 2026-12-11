// @vitest-environment happy-dom
// One uploaded file is limited to 100 MB: a larger one is refused before any
// upload, with the way to the cloud connections page.
import { afterEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const limits = vi.hoisted(() => ({ data: undefined as unknown }));
const invalidate = vi.hoisted(() => vi.fn());

const navigate = vi.hoisted(() => vi.fn());
vi.mock("@tanstack/react-router", () => ({ useNavigate: () => navigate }));
vi.mock("@tanstack/react-query", () => ({
  useQuery: () => ({ data: limits.data }),
  useQueryClient: () => ({ invalidateQueries: invalidate, setQueryData: vi.fn() }),
}));
vi.mock("@/lib/api/backendApi", () => ({
  backendApi: { getUploadLimits: vi.fn(), uploadFiles: vi.fn(() => new Promise(() => {})) },
}));
vi.mock("@/lib/analyses", () => ({ analysesKey: () => ["analyses"] }));
vi.mock("@/lib/analysis-messages", () => ({ createAnalysis: vi.fn() }));
vi.mock("@/lib/api/project-dashboard", () => ({ projectDashboardKey: () => ["project-dashboard"] }));
vi.mock("@/lib/pending-dashboard-analysis", () => ({ setPendingDashboardAnalysis: vi.fn() }));
vi.mock("@/lib/auto-insights-bot", () => ({ startAutoInsightsBot: vi.fn(), finishAutoInsightsBot: vi.fn() }));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn(), message: vi.fn(), success: vi.fn() }) }));
vi.mock("@/components/database/ConnectCloudModal", () => ({ ConnectCloudModal: () => null }));

import { backendApi } from "@/lib/api/backendApi";
import { UploadModal } from "../../src/components/dashboard/UploadModal";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  limits.data = undefined;
  invalidate.mockClear();
});

const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
});

/** What a self-hosted /api/limits answers. */
const SELF_HOSTED = { plan: "oss", max_file_bytes: 100 * 1024 * 1024, max_file_mb: 100, max_total_bytes: 12288 * 1024 * 1024, max_files: 10, batch_jobs: true };

describe("a file over the per-file limit", () => {
  it("is refused in the browser and points to the cloud connections", async () => {
    limits.data = SELF_HOSTED;
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    const file = new File(["a\n1\n"], "big.csv", { type: "text/csv" });
    Object.defineProperty(file, "size", { value: 100 * 1024 * 1024 + 1 });
    act(() => root!.render(<UploadModal open onOpenChange={() => {}} initialFiles={[file]} />));
    await flush();
    const text = document.body.textContent ?? "";
    expect(text).toContain("max. 100 MB per file");
    expect(text).toContain("Files larger than 100 MB");
    expect(text).toContain("cloud connections (GCS, AWS S3, Azure Blob, or an S3-compatible store such as SeaweedFS or MinIO)");
    expect(backendApi.uploadFiles).not.toHaveBeenCalled();
    const open = [...document.querySelectorAll("button")].find((b) => b.textContent === "Open cloud connections")!;
    act(() => open.click());
    expect(navigate).toHaveBeenCalledWith({ to: "/database" });
  });
});

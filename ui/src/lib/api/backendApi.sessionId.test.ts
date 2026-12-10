// The inference session id is sent to the backend and keyed on, so its fallback
// (no crypto.randomUUID, e.g. a non-secure context) must still come from a
// CSPRNG. CodeQL flagged the Math.random fallback in the 1.0.0 release scan.
import { afterEach, describe, expect, it, vi } from "vitest";

import { newInferenceSessionId } from "./backendApi";

describe("newInferenceSessionId", () => {
  afterEach(() => vi.restoreAllMocks());

  it("uses randomUUID when the platform has it", () => {
    const uuid = "123e4567-e89b-42d3-a456-426614174000";
    vi.spyOn(crypto, "randomUUID").mockReturnValue(uuid);
    expect(newInferenceSessionId()).toBe(uuid);
  });

  it("falls back to getRandomValues, never Math.random", () => {
    const original = crypto.randomUUID;
    // @ts-expect-error -- simulate a context without randomUUID
    crypto.randomUUID = undefined;
    const random = vi.spyOn(Math, "random");
    try {
      const a = newInferenceSessionId();
      const b = newInferenceSessionId();
      expect(a).toMatch(/^inf-[0-9a-f]{32}$/);
      expect(a).not.toBe(b);
      expect(random).not.toHaveBeenCalled();
    } finally {
      crypto.randomUUID = original;
    }
  });
});

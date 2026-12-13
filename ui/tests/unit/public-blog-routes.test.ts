// @vitest-environment node
/* eslint-disable @typescript-eslint/no-explicit-any -- the Supabase client is replaced by a recorder */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// /api/public/{blogs,upload-image,img/$name,email-subscribe} are reachable without
// a session, so each guard has to hold on its own. The Supabase admin client is
// replaced by a recorder; nothing here talks to a real project.
type Handler = (ctx: { request: Request; params?: Record<string, string> }) => Promise<Response>;

const KEY = "test-blog-key-0123456789";
let calls: { op: string; args: unknown[] }[];
let dbResult: { data?: unknown; error?: { message: string; code?: string } | null; count?: number };
let storage: {
  createBucket: ReturnType<typeof vi.fn>;
  upload: ReturnType<typeof vi.fn>;
  remove: ReturnType<typeof vi.fn>;
  download: ReturnType<typeof vi.fn>;
};
let createUser: ReturnType<typeof vi.fn>;
let upsertError: { code: string } | null;

function builder() {
  const b: any = new Proxy(
    {},
    {
      get(_t, op: string) {
        if (op === "then") return (res: any) => res({ ...dbResult, error: dbResult.error ?? null });
        return (...args: unknown[]) => {
          calls.push({ op, args });
          if (op === "maybeSingle" || op === "single")
            return Promise.resolve({ ...dbResult, error: dbResult.error ?? null });
          return b;
        };
      },
    },
  );
  return b;
}

async function route(file: string, method: string): Promise<Handler> {
  vi.resetModules();
  vi.doMock("@/integrations/supabase/primary-client.server", () => ({
    supabaseAdmin: {
      from: (table: string) => {
        calls.push({ op: "from", args: [table] });
        if (table === "email_subscriptions") {
          return {
            upsert: (...a: unknown[]) => {
              calls.push({ op: "upsert", args: a });
              return Promise.resolve({ error: upsertError });
            },
          };
        }
        return builder();
      },
      storage: {
        createBucket: storage.createBucket,
        from: () => ({
          upload: storage.upload,
          remove: storage.remove,
          download: storage.download,
        }),
      },
      auth: { admin: { createUser } },
    },
  }));
  const { Route } = await import(`@/routes/api/public/${file}`);
  return (Route.options as any).server.handlers[method] as Handler;
}

const auth = { Authorization: `Bearer ${KEY}` };
const req = (url: string, init: RequestInit = {}) => new Request(`http://ui.test${url}`, init);
const jsonReq = (
  url: string,
  method: string,
  body: unknown,
  headers: Record<string, string> = {},
) =>
  req(url, {
    method,
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });

beforeEach(() => {
  calls = [];
  dbResult = { data: { id: "x" }, error: null };
  upsertError = null;
  storage = {
    createBucket: vi.fn(async () => ({ error: null })),
    upload: vi.fn(async () => ({ error: null })),
    remove: vi.fn(async () => ({ error: null })),
    download: vi.fn(async () => ({ data: null, error: { message: "nope" } })),
  };
  createUser = vi.fn(async () => ({ data: { user: { id: "u1" } }, error: null }));
  vi.stubEnv("BLOG_API_KEY", KEY);
});
afterEach(() => vi.unstubAllEnvs());

describe("blog write auth", () => {
  const body = { title: "Hello" };

  it("refuses a missing, wrong, or partial token", async () => {
    const post = await route("blogs", "POST");
    for (const headers of [
      {},
      { Authorization: "Bearer nope" },
      { Authorization: `Bearer ${KEY}x` },
      { Authorization: KEY },
      { Authorization: `Bearer ${KEY.slice(0, -1)}` },
    ]) {
      expect(
        (await post({ request: jsonReq("/api/public/blogs", "POST", body, headers) })).status,
      ).toBe(401);
    }
    expect(calls.some((c) => c.op === "insert")).toBe(false);
  });

  it("fails closed when no token is configured, even for 'Bearer undefined'", async () => {
    vi.stubEnv("BLOG_API_KEY", "");
    delete process.env.BLOG_API_KEY;
    for (const [file, method] of [
      ["blogs", "POST"],
      ["blogs", "PUT"],
      ["blogs", "DELETE"],
      ["upload-image", "POST"],
      ["upload-image", "DELETE"],
    ] as const) {
      const h = await route(file, method);
      for (const a of ["Bearer undefined", "Bearer ", "Bearer", ""]) {
        const res = await h({
          request: jsonReq(`/api/public/${file}`, method, body, a ? { Authorization: a } : {}),
        });
        expect(res.status, `${file} ${method} ${JSON.stringify(a)}`).toBe(401);
      }
    }
    expect(calls.some((c) => ["insert", "update", "delete"].includes(c.op))).toBe(false);
  });

  it("accepts the right token", async () => {
    const post = await route("blogs", "POST");
    const res = await post({ request: jsonReq("/api/public/blogs", "POST", body, auth) });
    expect(res.status).toBe(201);
    expect(calls.find((c) => c.op === "insert")?.args[0]).toMatchObject({
      slug: "hello",
      title: "Hello",
    });
  });
});

describe("blogs input and error handling", () => {
  it("does not leak database error text", async () => {
    dbResult = {
      data: null,
      error: { message: 'relation "public.blogs" column secret_col violates', code: "XX000" },
    };
    vi.spyOn(console, "error").mockImplementation(() => {});
    const get = await route("blogs", "GET");
    const res = await get({ request: req("/api/public/blogs") });
    expect(res.status).toBe(500);
    expect(await res.text()).not.toMatch(/secret_col|relation/);
  });

  it("reports a duplicate slug as 409 without the constraint name", async () => {
    dbResult = { data: null, error: { message: "duplicate key blogs_slug_key", code: "23505" } };
    const post = await route("blogs", "POST");
    const res = await post({ request: jsonReq("/api/public/blogs", "POST", { title: "A" }, auth) });
    expect(res.status).toBe(409);
    expect(await res.text()).not.toMatch(/blogs_slug_key/);
  });

  it("answers a non-UUID id with 404 instead of a database error", async () => {
    const get = await route("blogs", "GET");
    const res = await get({ request: req("/api/public/blogs?id=1;drop") });
    expect(res.status).toBe(404);
    expect(calls.some((c) => c.op === "eq")).toBe(false);
  });

  it("strips LIKE wildcards and filter syntax from the search term", async () => {
    dbResult = { data: [], count: 0, error: null };
    const get = await route("blogs", "GET");
    await get({
      request: req(
        "/api/public/blogs?q=" +
          encodeURIComponent('a%b_c,d(e)"f*g:h') +
          "&tag=" +
          encodeURIComponent("x%y_z"),
      ),
    });
    const or = String(calls.find((c) => c.op === "or")?.args[0]);
    expect(or).toBe(
      ["title", "summary", "tags", "slug"].map((c) => `${c}.ilike.%a b c d e f g h%`).join(","),
    );
    expect(String(calls.find((c) => c.op === "ilike")?.args[1])).toBe("%x y z%");
  });

  it("rejects an oversized body with 413", async () => {
    const post = await route("blogs", "POST");
    const res = await post({
      request: jsonReq(
        "/api/public/blogs",
        "POST",
        { title: "T", html_content: "x".repeat(1_000_001) },
        auth,
      ),
    });
    expect(res.status).toBe(413);
    expect(calls.some((c) => c.op === "insert")).toBe(false);
  });

  it("lists publicly without a token", async () => {
    dbResult = { data: [{ id: "1" }], count: 1, error: null };
    const get = await route("blogs", "GET");
    const res = await get({ request: req("/api/public/blogs?limit=5") });
    expect(res.status).toBe(200);
    expect((await res.json()).pagination).toMatchObject({ page: 1, limit: 5, total: 1 });
  });
});

const PNG = Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0]);
const upload = (
  bytes: Uint8Array | string,
  type: string,
  headers: Record<string, string> = auth,
) => {
  const fd = new FormData();
  fd.set("file", new File([bytes as BlobPart], "a.bin", { type }));
  return req("/api/public/upload-image", { method: "POST", headers, body: fd });
};

describe("upload-image", () => {
  it("stores a real PNG under a generated name", async () => {
    const post = await route("upload-image", "POST");
    const res = await post({ request: upload(PNG, "image/png") });
    expect(res.status).toBe(201);
    const j = await res.json();
    expect(j.name).toMatch(/^[a-z0-9]+\.png$/);
    expect(storage.upload).toHaveBeenCalledOnce();
  });

  it("rejects HTML or script declared as an image", async () => {
    const post = await route("upload-image", "POST");
    for (const payload of [
      "<script>alert(1)</script>",
      "<svg xmlns='http://www.w3.org/2000/svg'/>",
    ]) {
      const res = await post({ request: upload(payload, "image/png") });
      expect(res.status).toBe(400);
    }
    expect(storage.upload).not.toHaveBeenCalled();
  });

  it("rejects a PNG that claims to be a JPEG", async () => {
    const post = await route("upload-image", "POST");
    expect((await post({ request: upload(PNG, "image/jpeg") })).status).toBe(400);
  });

  it("rejects SVG and unknown types, and empty files", async () => {
    const post = await route("upload-image", "POST");
    expect((await post({ request: upload("<svg/>", "image/svg+xml") })).status).toBe(400);
    expect((await post({ request: upload(new Uint8Array(0), "image/png") })).status).toBe(400);
  });

  it("requires the token", async () => {
    const post = await route("upload-image", "POST");
    expect((await post({ request: upload(PNG, "image/png", {}) })).status).toBe(401);
    expect(storage.createBucket).not.toHaveBeenCalled();
  });

  it("deletes only names this route issued", async () => {
    const del = await route("upload-image", "DELETE");
    for (const target of [
      "../x.png",
      "folder/x.png",
      "a/../../b.png",
      "x.svg",
      "x",
      "%2e%2e/x.png",
    ]) {
      const res = await del({
        request: req(`/api/public/upload-image?name=${encodeURIComponent(target)}`, {
          method: "DELETE",
          headers: auth,
        }),
      });
      expect(res.status, target).toBe(400);
    }
    expect(storage.remove).not.toHaveBeenCalled();
    const ok = await del({
      request: req("/api/public/upload-image?path=/api/public/img/abc123.png", {
        method: "DELETE",
        headers: auth,
      }),
    });
    expect(ok.status).toBe(200);
    expect(storage.remove).toHaveBeenCalledWith(["abc123.png"]);
  });
});

describe("img/$name", () => {
  it("404s on anything but a flat image name, without touching storage", async () => {
    const get = await route("img.$name", "GET");
    for (const name of ["../secret.png", "a/b.png", "x.svg", "x.html", "x.png.html", "..", ""]) {
      expect((await get({ request: req("/x"), params: { name } })).status, name).toBe(404);
    }
    expect(storage.download).not.toHaveBeenCalled();
  });

  it("serves the type from the extension, never from the stored object, with nosniff", async () => {
    storage.download.mockResolvedValue({
      data: new Blob(["<html>"], { type: "text/html" }),
      error: null,
    });
    const get = await route("img.$name", "GET");
    const res = await get({ request: req("/x"), params: { name: "abc.png" } });
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("image/png");
    expect(res.headers.get("x-content-type-options")).toBe("nosniff");
  });
});

describe("email-subscribe", () => {
  const post = async () => route("email-subscribe", "POST");
  const sub = (email: unknown, ip = "203.0.113.1") =>
    jsonReq("/api/public/email-subscribe", "POST", { email }, { "x-forwarded-for": ip });

  it("rejects an invalid or oversized address", async () => {
    const h = await post();
    let n = 0;
    for (const e of ["", "nope", "a@b", "a b@c.de", 12, null, `${"x".repeat(250)}@a.io`]) {
      expect((await h({ request: sub(e, `198.51.100.${100 + n++}`) })).status, String(e)).toBe(400);
    }
    expect(calls.some((c) => c.op === "upsert")).toBe(false);
  });

  it("subscribes without marking the address confirmed", async () => {
    const h = await post();
    const res = await h({ request: sub("New@Example.com", "198.51.100.10") });
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ ok: true });
    expect(calls.find((c) => c.op === "upsert")?.args[0]).toMatchObject({
      email: "new@example.com",
    });
    expect(createUser.mock.calls[0][0]).toMatchObject({
      email: "new@example.com",
      email_confirm: false,
    });
  });

  it("answers an existing account exactly like a new one", async () => {
    createUser.mockResolvedValue({
      data: { user: null },
      error: {
        code: "email_exists",
        status: 422,
        message: "A user with this email address has already been registered",
      },
    });
    const h = await post();
    const res = await h({ request: sub("old@example.com", "198.51.100.11") });
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ ok: true });
  });

  it("returns a generic error and never logs the address", async () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    upsertError = { code: "XX000" };
    const h = await post();
    const res = await h({ request: sub("secret.person@example.com", "198.51.100.12") });
    expect(res.status).toBe(500);
    expect(await res.text()).not.toContain("secret.person");
    expect(JSON.stringify(log.mock.calls)).not.toContain("secret.person");
  });

  it("limits a caller to five attempts a minute", async () => {
    const h = await post();
    const codes: number[] = [];
    for (let i = 0; i < 7; i++)
      codes.push((await h({ request: sub(`u${i}@example.com`, "198.51.100.77") })).status);
    expect(codes).toEqual([200, 200, 200, 200, 200, 429, 429]);
    // another caller is unaffected
    expect((await h({ request: sub("z@example.com", "198.51.100.78") })).status).toBe(200);
  });
});

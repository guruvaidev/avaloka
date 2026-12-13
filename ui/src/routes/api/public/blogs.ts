import { createFileRoute } from "@tanstack/react-router";
import { supabaseAdmin } from "@/integrations/supabase/primary-client.server";
import { hasWriteAccess, UUID } from "@/lib/blog-api.server";

const MAX_TITLE = 300;
const MAX_HTML = 1_000_000;
const MAX_SUMMARY = 2000;

const CORS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization",
  "Access-Control-Max-Age": "86400",
};

function json(body: Record<string, unknown>, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...CORS },
  });
}

function slugify(input: string): string {
  return input
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

function checkWriteAuth(request: Request): Response | null {
  return hasWriteAccess(request) ? null : json({ error: "Unauthorized" }, 401);
}

// A database error message can name tables, columns and constraints. Log it
// for the operator, tell the caller only that the request failed.
function dbFailure(error: { message?: string }): Response {
  console.error("[blogs] database error:", error?.message);
  return json({ error: "Request failed" }, 500);
}

function tooLarge(p: { title?: unknown; summary?: unknown; html_content?: unknown }): string | null {
  if (typeof p.title === "string" && p.title.length > MAX_TITLE) return `title is limited to ${MAX_TITLE} characters`;
  if (typeof p.summary === "string" && p.summary.length > MAX_SUMMARY) return `summary is limited to ${MAX_SUMMARY} characters`;
  if (typeof p.html_content === "string" && p.html_content.length > MAX_HTML) return "html_content is too large";
  return null;
}

type BlogPayload = {
  id?: string;
  slug?: string;
  title?: string;
  summary?: string | null;
  created_date?: string;
  image?: string | null;
  html_content?: string;
  related?: unknown;
  tags?: string | string[];
};

function normalizeTags(tags?: string | string[]): string {
  if (Array.isArray(tags)) {
    return tags.map((t) => String(t).trim()).filter(Boolean).join(",");
  }
  return String(tags ?? "")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean)
    .join(",");
}

export const Route = createFileRoute("/api/public/blogs")({
  server: {
    handlers: {
      OPTIONS: async () => new Response(null, { status: 204, headers: CORS }),

      // 1. LIST (search + tag filter + pagination) OR GET SINGLE (by slug / id)
      GET: async ({ request }) => {
        const admin = supabaseAdmin as any;
        const url = new URL(request.url);
        const id = url.searchParams.get("id")?.trim();
        const slug = url.searchParams.get("slug")?.trim();

        if (id || slug) {
          if (id && !UUID.test(id)) return json({ error: "Blog not found" }, 404);
          let query = admin.from("blogs").select("*");
          query = id ? query.eq("id", id) : query.eq("slug", slug);
          const { data, error } = await query.maybeSingle();
          if (error) return dbFailure(error);
          if (!data) return json({ error: "Blog not found" }, 404);
          return json({ ok: true, blog: data });
        }

        const q = (url.searchParams.get("q") ?? "").trim();
        const tag = (url.searchParams.get("tag") ?? "").trim();
        const page = Math.max(1, Number(url.searchParams.get("page") ?? "1") || 1);
        const limit = Math.min(100, Math.max(1, Number(url.searchParams.get("limit") ?? "10") || 10));
        const from = (page - 1) * limit;
        const to = from + limit - 1;

        let query = admin
          .from("blogs")
          .select("*", { count: "exact" })
          .order("created_date", { ascending: false })
          .range(from, to);

        if (q) {
          // Strip PostgREST filter delimiters (commas/parens) before .or()
          // and the characters that are LIKE wildcards or PostgREST syntax.
          const safeQ = q.replace(/[,()"'\\%_*:]/g, " ").replace(/\s+/g, " ").trim().slice(0, 100);
          if (safeQ) {
            query = query.or(
              `title.ilike.%${safeQ}%,summary.ilike.%${safeQ}%,tags.ilike.%${safeQ}%,slug.ilike.%${safeQ}%`,
            );
          }
        }

        if (tag) {
          query = query.ilike("tags", `%${tag.replace(/[\\%_]/g, " ").slice(0, 100)}%`);
        }

        const { data, count, error } = await query;
        if (error) return dbFailure(error);

        const total = count ?? 0;
        return json({
          ok: true,
          items: data ?? [],
          pagination: {
            page,
            limit,
            total,
            totalPages: Math.max(1, Math.ceil(total / limit)),
          },
        });
      },

      // 2. ADD BLOG
      POST: async ({ request }) => {
        const denied = checkWriteAuth(request);
        if (denied) return denied;

        let body: BlogPayload;
        try {
          body = await request.json();
        } catch {
          return json({ error: "Invalid JSON body" }, 400);
        }

        const title = String(body.title ?? "").trim();
        const slug = slugify(String(body.slug ?? title));
        if (!title) return json({ error: "title is required" }, 400);
        const big = tooLarge(body);
        if (big) return json({ error: big }, 413);
        if (!slug) return json({ error: "valid slug or title is required" }, 400);

        const row: Record<string, unknown> = {
          slug,
          title,
          summary: body.summary ?? null,
          image: body.image ?? null,
          html_content: String(body.html_content ?? ""),
          related: Array.isArray(body.related) ? body.related : [],
          tags: normalizeTags(body.tags),
        };
        if (body.created_date) row.created_date = body.created_date;

        const admin = supabaseAdmin as any;
        const { data, error } = await admin
          .from("blogs")
          .insert(row)
          .select("*")
          .single();

        if (error) {
          if (error.code === "23505") return json({ error: "A blog with that slug already exists" }, 409);
          return dbFailure(error);
        }
        return json({ ok: true, blog: data }, 201);
      },

      // 3. UPDATE BLOG (match by id or slug)
      PUT: async ({ request }) => handleUpdate(request),
      PATCH: async ({ request }) => handleUpdate(request),

      // 4. DELETE BLOG (by ?id= / ?slug= or JSON body { id, slug })
      DELETE: async ({ request }) => {
        const denied = checkWriteAuth(request);
        if (denied) return denied;

        const url = new URL(request.url);
        let id = url.searchParams.get("id")?.trim();
        let slug = url.searchParams.get("slug")?.trim();

        if (!id && !slug) {
          try {
            const body = (await request.json()) as { id?: string; slug?: string };
            id = body?.id?.trim();
            slug = body?.slug?.trim();
          } catch {
            // ignore empty body
          }
        }

        if (!id && !slug) {
          return json({ error: "Provide id or slug to delete" }, 400);
        }

        if (id && !UUID.test(id)) return json({ error: "Blog not found" }, 404);
        const admin = supabaseAdmin as any;
        let query = admin.from("blogs").delete();
        query = id ? query.eq("id", id) : query.eq("slug", slug);

        const { data, error } = await query.select("id, slug");
        if (error) return dbFailure(error);
        if (!data || data.length === 0) return json({ error: "Blog not found" }, 404);

        return json({ ok: true, deleted: data[0] });
      },
    },
  },
});

async function handleUpdate(request: Request): Promise<Response> {
  const denied = checkWriteAuth(request);
  if (denied) return denied;

  let body: BlogPayload & { target_slug?: string };
  try {
    body = await request.json();
  } catch {
    return json({ error: "Invalid JSON body" }, 400);
  }

  const url = new URL(request.url);
  const id = (body.id ?? url.searchParams.get("id") ?? "").trim();
  const matchSlug = (body.target_slug ?? url.searchParams.get("slug") ?? (!id ? body.slug : "") ?? "").trim();

  if (!id && !matchSlug) {
    return json({ error: "Provide id or slug to update" }, 400);
  }
  if (id && !UUID.test(id)) return json({ error: "Blog not found" }, 404);
  const big = tooLarge(body);
  if (big) return json({ error: big }, 413);

  const updates: Record<string, unknown> = {
    updated_at: new Date().toISOString(),
  };
  if (body.slug !== undefined) updates.slug = slugify(String(body.slug));
  if (body.title !== undefined) updates.title = String(body.title).trim();
  if (body.summary !== undefined) updates.summary = body.summary;
  if (body.created_date !== undefined) updates.created_date = body.created_date;
  if (body.image !== undefined) updates.image = body.image;
  if (body.html_content !== undefined) updates.html_content = String(body.html_content);
  if (body.related !== undefined) updates.related = Array.isArray(body.related) ? body.related : [];
  if (body.tags !== undefined) updates.tags = normalizeTags(body.tags);

  const admin = supabaseAdmin as any;
  let query = admin.from("blogs").update(updates);
  query = id ? query.eq("id", id) : query.eq("slug", matchSlug);

  const { data, error } = await query.select("*").maybeSingle();
  if (error) {
    if (error.code === "23505") return json({ error: "A blog with that slug already exists" }, 409);
    return dbFailure(error);
  }
  if (!data) return json({ error: "Blog not found" }, 404);

  return json({ ok: true, blog: data });
}
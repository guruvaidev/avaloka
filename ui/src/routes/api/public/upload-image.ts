import { createFileRoute } from "@tanstack/react-router";
import { supabaseAdmin } from "@/integrations/supabase/primary-client.server";
import { hasWriteAccess, IMAGE_NAME, sniffImage } from "@/lib/blog-api.server";

const BUCKET = "blog-images";
const MAX_BYTES = 10 * 1024 * 1024; // 10 MB

const ALLOWED_TYPES: Record<string, string> = {
  "image/png": "png",
  "image/jpeg": "jpg",
  "image/jpg": "jpg",
  "image/webp": "webp",
  "image/gif": "gif",
};

const CORS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, DELETE, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization",
  "Access-Control-Max-Age": "86400",
};

function json(body: Record<string, unknown>, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...CORS },
  });
}

function checkWriteAuth(request: Request): Response | null {
  return hasWriteAccess(request) ? null : json({ error: "Unauthorized" }, 401);
}

function getOrigin(request: Request): string {
  const url = new URL(request.url);
  const proto =
    request.headers.get("x-forwarded-proto")?.split(",")[0].trim() ||
    url.protocol.replace(":", "");
  const host =
    request.headers.get("x-forwarded-host")?.split(",")[0].trim() ||
    request.headers.get("host")?.trim() ||
    url.host;
  return `${proto}://${host}`;
}

async function ensurePublicBucket() {
  const { error } = await supabaseAdmin.storage.createBucket(BUCKET, {
    public: true,
    fileSizeLimit: MAX_BYTES,
    allowedMimeTypes: Object.keys(ALLOWED_TYPES),
  });
  if (error && !/already exists|duplicate/i.test(error.message)) {
    throw new Error(error.message);
  }
}

export const Route = createFileRoute("/api/public/upload-image")({
  server: {
    handlers: {
      OPTIONS: async () => new Response(null, { status: 204, headers: CORS }),

      POST: async ({ request }) => {
        const denied = checkWriteAuth(request);
        if (denied) return denied;

        let formData: FormData;
        try {
          formData = await request.formData();
        } catch {
          return json(
            { error: "Expected multipart/form-data with a 'file' field" },
            400,
          );
        }

        const file = formData.get("file");
        if (!(file instanceof File)) {
          return json({ error: "Missing 'file' upload" }, 400);
        }

        const declared = ALLOWED_TYPES[file.type];
        if (!declared) {
          return json(
            { error: "Unsupported image type. Allowed: png, jpg, webp, gif" },
            400,
          );
        }

        if (file.size === 0 || file.size > MAX_BYTES) {
          return json({ error: "Image must be between 1 byte and 10 MB" }, 400);
        }

        const bytes = new Uint8Array(await file.arrayBuffer());
        // The Content-Type is whatever the client says; the bytes decide.
        const ext = sniffImage(bytes);
        if (!ext || ext !== declared) {
          return json({ error: "File content is not a valid image of the declared type" }, 400);
        }

        try {
          await ensurePublicBucket();
        } catch (err) {
          console.error("[upload-image] bucket init failed:", err instanceof Error ? err.message : err);
          return json({ error: "Storage is not available" }, 500);
        }

        const shortId = `${crypto.randomUUID().replace(/-/g, "").slice(0, 8)}${Date.now().toString(36)}`;
        const fileName = `${shortId}.${ext}`;

        const { error: upErr } = await supabaseAdmin.storage
          .from(BUCKET)
          .upload(fileName, bytes, {
            contentType: file.type,
            upsert: false,
          });

        if (upErr) {
          console.error("[upload-image] upload failed:", upErr.message);
          return json({ error: "Upload failed" }, 500);
        }

        const shortPath = `/api/public/img/${fileName}`;
        const url = `${getOrigin(request)}${shortPath}`;

        return json(
          {
            ok: true,
            bucket: BUCKET,
            name: fileName,
            path: shortPath,
            url,
          },
          201,
        );
      },

      DELETE: async ({ request }) => {
        const denied = checkWriteAuth(request);
        if (denied) return denied;

        const params = new URL(request.url).searchParams;
        let target =
          params.get("name")?.trim() || params.get("path")?.trim() || "";

        if (!target) {
          try {
            const body = (await request.json()) as {
              name?: string;
              path?: string;
            };
            target = body?.name?.trim() || body?.path?.trim() || "";
          } catch {
            // ignore empty body
          }
        }

        // Normalize full URL or /api/public/img/<name> down to the storage object key
        target = target
          .replace(/^https?:\/\/[^/]+/, "")
          .replace(/^\/?api\/public\/img\//, "");

        // Only names this route itself issues: no folders, no dots but the extension.
        if (!IMAGE_NAME.test(target)) {
          return json({ error: "Valid 'name' or 'path' is required" }, 400);
        }

        const { error } = await supabaseAdmin.storage
          .from(BUCKET)
          .remove([target]);
        if (error) {
          console.error("[upload-image] delete failed:", error.message);
          return json({ error: "Delete failed" }, 500);
        }

        return json({ ok: true, deleted: target });
      },
    },
  },
});
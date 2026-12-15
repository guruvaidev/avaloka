// Shared guards for the public blog / image / subscribe routes. These routes
// sit under /api/public, so nothing in front of them authenticates the caller:
// every check has to be made here.
import { timingSafeEqual } from "node:crypto";

export const CORS_ORIGIN = "*";

/**
 * Write access to /api/public/blogs and /api/public/upload-image is a single
 * shared bearer token (BLOG_API_KEY). Fails closed: an unset or empty token
 * denies every write, and the comparison is constant-time. Returns true when
 * the request may write.
 */
export function hasWriteAccess(request: Request): boolean {
  const key = process.env.BLOG_API_KEY;
  if (!key) return false;
  const header = request.headers.get("authorization") ?? "";
  const m = /^Bearer (.+)$/.exec(header);
  if (!m) return false;
  const a = Buffer.from(m[1]);
  const b = Buffer.from(key);
  // timingSafeEqual needs equal lengths; compare against self on mismatch so
  // the time does not depend on where the strings differ.
  if (a.length !== b.length) {
    timingSafeEqual(b, b);
    return false;
  }
  return timingSafeEqual(a, b);
}

/** Fixed-window per-key counter. In-memory: one window per server process. */
export function makeRateLimiter(limit: number, windowMs: number, maxKeys = 5000) {
  const hits = new Map<string, { n: number; reset: number }>();
  return (key: string, now = Date.now()): boolean => {
    const cur = hits.get(key);
    if (!cur || cur.reset <= now) {
      if (hits.size >= maxKeys) {
        for (const [k, v] of hits) if (v.reset <= now) hits.delete(k);
        if (hits.size >= maxKeys) hits.clear();
      }
      hits.set(key, { n: 1, reset: now + windowMs });
      return true;
    }
    cur.n += 1;
    return cur.n <= limit;
  };
}

/** The caller's address as the proxy in front of the UI reports it. */
export function clientKey(request: Request): string {
  const fwd = request.headers.get("x-forwarded-for")?.split(",")[0].trim();
  return fwd || request.headers.get("x-real-ip") || "unknown";
}

/** The image type a file's own first bytes declare, or null. */
export function sniffImage(b: Uint8Array): "png" | "jpg" | "webp" | "gif" | null {
  const starts = (sig: number[], at = 0) => sig.every((v, i) => b[at + i] === v);
  if (starts([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return "png";
  if (starts([0xff, 0xd8, 0xff])) return "jpg";
  if (starts([0x47, 0x49, 0x46, 0x38]) && (b[4] === 0x37 || b[4] === 0x39) && b[5] === 0x61)
    return "gif";
  if (starts([0x52, 0x49, 0x46, 0x46]) && starts([0x57, 0x45, 0x42, 0x50], 8)) return "webp";
  return null;
}

export const IMAGE_NAME = /^[a-zA-Z0-9_-]+\.(png|jpg|jpeg|webp|gif)$/i;
export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

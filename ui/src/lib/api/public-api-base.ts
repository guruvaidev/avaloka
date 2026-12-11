/**
 * The API address a user's own scripts can call, for copyable snippets.
 *
 * Only what the operator declares in PUBLIC_API_BASE. The UI server's API_BASE
 * is an in-cluster address the browser never has, and the browser itself calls
 * the API through the UI's proxy, so there is nothing safe to guess from.
 * "" when unset, or not a plain http(s) URL.
 */
import { runtimeEnv } from "@/lib/runtime-env";

export function publicApiBase(raw: string = runtimeEnv.PUBLIC_API_BASE): string {
  try {
    const url = new URL(raw.trim());
    if (!/^https?:$/.test(url.protocol) || url.username || url.password || url.search || url.hash)
      return "";
    const base = url.href.replace(/\/+$/, "");
    // A quote would end the cURL snippet's quoted URL.
    return base.includes("'") ? "" : base;
  } catch {
    return "";
  }
}

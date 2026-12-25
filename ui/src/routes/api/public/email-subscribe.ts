import { createFileRoute } from "@tanstack/react-router";
import { supabaseAdmin } from "@/integrations/supabase/primary-client.server";
import { clientKey, makeRateLimiter } from "@/lib/blog-api.server";

const CORS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
  "Access-Control-Max-Age": "86400",
};

function json(body: Record<string, unknown>, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...CORS },
  });
}

// 5 attempts a minute per address. Per process, so it blunts scripted abuse
// of an unauthenticated endpoint; it is not a substitute for an edge limit.
const allow = makeRateLimiter(5, 60_000);

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const MAX_EMAIL = 254;
const MAX_NAME = 120;

function isAlreadyRegistered(err: { status?: number; code?: string; message?: string }): boolean {
  return (
    err.code === "email_exists" ||
    err.code === "user_already_exists" ||
    /already (been )?registered|already exists/i.test(err.message ?? "")
  );
}

export const Route = createFileRoute("/api/public/email-subscribe")({
  server: {
    handlers: {
      OPTIONS: async () => new Response(null, { status: 204, headers: CORS }),
      POST: async ({ request }) => {
        if (!allow(clientKey(request))) {
          return json({ error: "Too many requests, please try again in a minute" }, 429);
        }

        let payload: { email?: unknown; fullName?: unknown };
        try {
          payload = await request.json();
        } catch {
          return json({ error: "Invalid JSON body" }, 400);
        }

        const email = String(payload?.email ?? "").trim().toLowerCase();
        if (email.length > MAX_EMAIL || !EMAIL.test(email)) {
          return json({ error: "Valid email is required" }, 400);
        }
        const fullName = String(payload?.fullName ?? "").trim().slice(0, MAX_NAME) || null;

        const admin = supabaseAdmin as any;

        // 1. Store the subscription (idempotent).
        const { error: subErr } = await admin
          .from("email_subscriptions")
          .upsert({ email, updated_at: new Date().toISOString() }, { onConflict: "email" });
        if (subErr) {
          // Never log the address: it is the only personal data here.
          console.error("[email-subscribe] could not store subscription:", subErr.code);
          return json({ error: "Something went wrong, please try again later" }, 500);
        }

        // 2. Create the free account. It is NOT marked confirmed: the address was
        // typed by an anonymous caller, and confirming it would let anyone create
        // a verified account for somebody else's mailbox. The owner proves the
        // address the first time they sign in. An address that already has an
        // account gets the same answer as a new one, so this cannot be used to
        // find out who is registered.
        const { data: created, error: createErr } = await supabaseAdmin.auth.admin.createUser({
          email,
          email_confirm: false,
          user_metadata: { full_name: fullName, source: "email_subscription" },
        });
        if (createErr) {
          if (isAlreadyRegistered(createErr as any)) return json({ ok: true });
          console.error("[email-subscribe] could not create account:", (createErr as any).code ?? (createErr as any).status);
          return json({ error: "Something went wrong, please try again later" }, 500);
        }

        if (created?.user) {
          // Normalize profile to personal Free plan
          await admin
            .from("profiles")
            .update({
              organization_id: null,
              selected_plan: "free",
              updated_at: new Date().toISOString(),
            })
            .or(`id.eq.${created.user.id},user_id.eq.${created.user.id}`);
        }

        return json({ ok: true });
      },
    },
  },
});

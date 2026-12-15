CREATE TABLE IF NOT EXISTS public.email_subscriptions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.email_subscriptions ENABLE ROW LEVEL SECURITY;

-- Service-role only (the subscribe route). RLS has no policy for anon/authenticated,
-- but TRUNCATE ignores RLS, so take every API-role privilege away explicitly.
REVOKE ALL ON TABLE public.email_subscriptions FROM PUBLIC, anon, authenticated;
GRANT ALL ON TABLE public.email_subscriptions TO service_role;

NOTIFY pgrst, 'reload schema';

CREATE TABLE IF NOT EXISTS public.blogs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug text NOT NULL UNIQUE,
  title text NOT NULL,
  summary text,
  created_date timestamptz NOT NULL DEFAULT now(),
  image text,
  html_content text NOT NULL DEFAULT '',
  related jsonb NOT NULL DEFAULT '[]'::jsonb,
  tags text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_blogs_created_date ON public.blogs (created_date DESC);

ALTER TABLE public.blogs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Public read access for blogs" ON public.blogs;
CREATE POLICY "Public read access for blogs"
  ON public.blogs
  FOR SELECT
  TO anon, authenticated
  USING (true);

-- Read-only for the API roles: no default INSERT/UPDATE/DELETE/TRUNCATE.
REVOKE ALL ON TABLE public.blogs FROM PUBLIC, anon, authenticated;
GRANT SELECT ON TABLE public.blogs TO anon, authenticated;
GRANT ALL ON TABLE public.blogs TO service_role;

NOTIFY pgrst, 'reload schema';

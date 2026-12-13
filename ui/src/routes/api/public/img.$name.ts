import { createFileRoute } from "@tanstack/react-router";
import { supabaseAdmin } from "@/integrations/supabase/primary-client.server";
import { IMAGE_NAME as SAFE_NAME } from "@/lib/blog-api.server";

const BUCKET = "blog-images";

const MIME_BY_EXT: Record<string, string> = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  webp: "image/webp",
  gif: "image/gif",
};

export const Route = createFileRoute("/api/public/img/$name")({
  server: {
    handlers: {
      GET: async ({ params }) => {
        const name = params.name ?? "";
        const match = SAFE_NAME.exec(name);
        if (!match) {
          return new Response("Not found", { status: 404 });
        }

        const { data, error } = await supabaseAdmin.storage
          .from(BUCKET)
          .download(name);

        if (error || !data) {
          return new Response("Not found", { status: 404 });
        }

        const ext = match[1].toLowerCase();
        const contentType = MIME_BY_EXT[ext];

        return new Response(await data.arrayBuffer(), {
          status: 200,
          headers: {
            "Content-Type": contentType,
            "Cache-Control": "public, max-age=31536000, immutable",
            "Access-Control-Allow-Origin": "*",
            "X-Content-Type-Options": "nosniff",
          },
        });
      },
    },
  },
});
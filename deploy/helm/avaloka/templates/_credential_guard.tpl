{{/*
Refuse to render when a deployment that asked for its own credentials is still
carrying Supabase's published demo keys.

Those keys are public: anyone can mint a service_role token against a cluster
that still uses them. The chart defaults to them so a local `helm install`
works with no setup, so this guard is opt-in -- but once
`supabase.requireOwnCredentials` is set, shipping the demo values becomes a
render error rather than a quiet security hole.
*/}}
{{- define "avaloka.checkSupabaseCredentials" -}}
{{- if and .Values.supabase.requireOwnCredentials .Values.supabase.enabled -}}
{{- if not (.Values.supabase.jwtSecret | default "") -}}
{{- fail "supabase.enabled is true but supabase.jwtSecret is empty. The chart ships no credentials on purpose -- a usable secret in a public repository is a forgeable auth stack. Generate one with: openssl rand -base64 48 | tr -d '\n', mint anonKey and serviceKey HS256-signed with it, and pass all three with --set-string (or export SUPABASE_JWT_SECRET / SUPABASE_ANON_KEY / SUPABASE_SERVICE_KEY and let `make up` forward them). Set supabase.requireOwnCredentials=false only for a throwaway loopback cluster." -}}
{{- end -}}
{{- if not (.Values.supabase.anonKey | default "") -}}
{{- fail "supabase.enabled is true but supabase.anonKey is empty. Mint it HS256-signed with your jwtSecret; PostgREST verifies the signature and answers PGRST301 otherwise." -}}
{{- end -}}
{{- if not (.Values.supabase.serviceKey | default "") -}}
{{- fail "supabase.enabled is true but supabase.serviceKey is empty. Mint it HS256-signed with your jwtSecret. This token grants full read/write and bypasses row-level security, so it must be yours." -}}
{{- end -}}
{{- if eq (.Values.supabase.jwtSecret | default "") "super-secret-jwt-token-with-at-least-32-characters-long" -}}
{{- fail "supabase.requireOwnCredentials is true but supabase.jwtSecret is still Supabase's published demo secret. Generate one with: openssl rand -base64 48 | tr -d '\n', then mint anonKey and serviceKey signed with it (HS256)." -}}
{{- end -}}
{{- if contains "supabase-demo" (.Values.supabase.anonKey | default "") -}}
{{- fail "supabase.requireOwnCredentials is true but supabase.anonKey is still the published demo key (iss=supabase-demo). Mint your own, signed with your jwtSecret." -}}
{{- end -}}
{{- if contains "supabase-demo" (.Values.supabase.serviceKey | default "") -}}
{{- fail "supabase.requireOwnCredentials is true but supabase.serviceKey is still the published demo key (iss=supabase-demo). That token grants full read/write on every table and bypasses row-level security. Mint your own." -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Refuse to render a lineage database URL that would go nowhere.

lineage.databaseUrl is delivered through the chart's own Secret, because it
carries a password. With existingSecret the chart renders no Secret, so the
value would be dropped and every pod would quietly fall back to POSTGRES_URL --
or, with no Postgres at all, switch lineage off. Either way the operator asked
for one database and got another without being told.
*/}}
{{- define "avaloka.checkLineageDatabaseUrl" -}}
{{- if and .Values.existingSecret (.Values.lineage).databaseUrl -}}
{{- fail (printf "lineage.databaseUrl is set but existingSecret=%q means this chart renders no Secret to carry it, so no pod would receive it. Add the key AVALOKA_LINEAGE_DB_URL to that Secret yourself and leave lineage.databaseUrl empty." .Values.existingSecret) -}}
{{- end -}}
{{- end -}}

{{/*
Refuse to render admin.emails together with Supabase email autoconfirm.

With autoconfirm on, gotrue confirms a new account without the owner ever
clicking a link. An address listed in admin.emails that has no account yet can
then be registered by anyone, and the migrate hook would grant it admin (and
the web UI would let it run the support desk). Only the in-cluster gotrue reads
supabase.auth.autoconfirm, so the check applies when supabase.enabled is true;
a hosted Supabase project's setting is not visible to the chart.
*/}}
{{- define "avaloka.checkAdminAutoconfirm" -}}
{{- if and .Values.supabase.enabled (include "avaloka.adminEmails" .) -}}
{{- if eq ((.Values.supabase.auth).autoconfirm | toString | lower) "true" -}}
{{- fail "admin.emails is set while supabase.auth.autoconfirm is true. With autoconfirm on, anyone can sign up with a listed address that has no account yet, without proving they own it, and would be granted admin. Fix one of: set supabase.auth.autoconfirm=false (and fill supabase.auth.smtp so confirmation mail is delivered), or leave admin.emails empty." -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Refuse memory.pgvector.externalUrl together with existingSecret: with existingSecret
the chart renders no Secret, so the URL would reach no pod and Layer 4 would quietly
use POSTGRES_URL instead.
*/}}
{{- define "avaloka.checkPgvectorExternalUrl" -}}
{{- if and .Values.existingSecret (eq ((.Values.memory).l4Backend | default "none") "pgvector") (dig "externalUrl" "" ((.Values.memory).pgvector | default dict)) -}}
{{- fail (printf "memory.pgvector.externalUrl is set but existingSecret=%q means this chart renders no Secret to carry it. Add the key MEMORY_L4_PGVECTOR_URL to that Secret yourself and leave memory.pgvector.externalUrl empty." .Values.existingSecret) -}}
{{- end -}}
{{- end -}}

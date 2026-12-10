# Upgrade note: Layer 4 on pgvector, and why not to swap the Postgres image

> **Warning: never change the Postgres image under an existing data directory.**
> Starting `pgvector/pgvector:pg16` (Debian, glibc) on a volume that
> `postgres:16-alpine` (musl) wrote starts without any warning and then silently
> breaks text indexes: lookups miss rows and `ORDER BY` changes. This applies to
> any image change with a different libc or glibc version, not only pgvector.
> Back up, then dump and restore into a fresh volume. The full section (what
> happens, how to detect it, the repair, the safe path, what was not tested) is
> "Changing the Postgres image under an existing data directory" in
> [INSTALL.md](INSTALL.md) and `docs/deployment.md`.

Layer 4 episodic memory can live in PostgreSQL with the `vector` extension
(`MEMORY_L4_BACKEND=pgvector`, default stays `none`). The chart's Postgres is
`postgres:16-alpine`, which has no pgvector. This note records what was measured
when that image was replaced by the candidate `pgvector/pgvector:pg16`, and what
to do instead.

## Summary

| Option | Verdict |
| --- | --- |
| Start `pgvector/pgvector:pg16` on the data directory `postgres:16-alpine` wrote | Starts without a warning and then returns wrong query results. Do not. |
| Dump the old database and restore it into a fresh pgvector Postgres | Works. Counts and checksums identical, roles and extensions kept. |
| A separate pgvector Postgres for Layer 4 only (`memory.l4Backend=pgvector`) | **Recommended.** Nothing to migrate, main Postgres untouched, opt-in. |
| A managed Postgres that offers `CREATE EXTENSION vector` | Fine: `memory.pgvector.externalUrl`. |

## Recommended: a separate Postgres for Layer 4

```bash
helm upgrade --install avaloka deploy/helm/avaloka --reset-then-reuse-values \
  --set memory.l4Backend=pgvector
```

The chart then renders one StatefulSet and two Services (`<release>-pgvector`,
`-hl`), pinned by digest to `pgvector/pgvector:pg16`, and points the app at it
with `MEMORY_L4_PGVECTOR_URL`. It starts empty and holds one table, so there is
no data to carry over, and `postgres.image` stays `postgres:16-alpine`. With the
default values (`memory.l4Backend: none`) none of this renders; a test pins that
the default chart's objects are unchanged.

Other placements:

- `--set memory.pgvector.externalUrl=postgresql://...` uses a database you run
  (it needs `CREATE EXTENSION vector`, or the extension already created). The
  chart deploys nothing and keeps the URL in its Secret.
- `--set memory.pgvector.deploy=false` with no URL uses `POSTGRES_URL`. If that
  server lacks pgvector the app logs "pgvector extension not available" once and
  Layer 4 stays off; nothing crashes.
- Turning it off again: `memory.l4Backend=none`. The table stays; drop it to
  remove the stored text (`DROP TABLE l4_episodic_insights`), or use the forget
  flows, which delete with SQL.

The schema is created by the backend on first connect (`CREATE EXTENSION IF NOT
EXISTS vector`, the table, an HNSW cosine index, a btree on `session_id`),
idempotently and under an advisory lock. There is no Supabase migration: the
memory plane's Postgres (`POSTGRES_URL`) is not the database those migrations
run against.

## What was measured: swapping the image under an existing volume

Host: Apple silicon, Docker 29.6.2, arm64 native. Images:

| | `postgres:16-alpine` | `pgvector/pgvector:pg16` |
| --- | --- | --- |
| digest | `sha256:721873c3...80ea` | `sha256:484e8380...e579f` (index; amd64 + arm64) |
| size on disk | 288 MB | 480 MB |
| OS / libc | Alpine Linux, musl | Debian 12, glibc 2.36 |
| PostgreSQL | 16.15 | 16.16 |
| pgvector | none | 0.8.7 |

Test data: two databases, roles `app_ro` and `app_rw`, extensions pgcrypto,
uuid-ossp, pg_trgm, amcheck; 300,000 rows (261 MB) in tables with unique,
btree, GIN (trigram, jsonb) indexes over mixed-case, punctuated and accented
text (the strings whose order differs between byte order and `en_US.utf8`).
Both clusters report `en_US.utf8` as their collation.

**Same data directory under the new image.** It starts ("Database directory
appears to contain a database; Skipping initialization") and accepts
connections. Nothing in the log or in `pg_database` warns: the alpine cluster
records no collation version (`datcollversion` is empty), so Postgres has
nothing to compare with glibc's 2.36. Then:

- `pg_amcheck --heapallindexed`: **4 of the 6 text btree indexes failed** ("item
  order invariant violated", "high key invariant violated"): `users_email_idx`
  (unique), `users_name_idx`, `artifacts_path_idx`, `events_k_idx`. The same
  check on the alpine instance before the swap was clean.
- An index range scan, `WHERE email >= 'a' AND email < 'b'`, returned **0 rows**;
  the same query by sequential scan returned **38,464**. Lookups through a
  corrupt index miss rows; a unique index can admit duplicates.
- `ORDER BY` differs: musl sorts by byte (`Bob | Zoe | a b | a-b | a_b | apple |
  bob | Ärger`), glibc by locale (`a b | a-b | a_b | apple | Ärger | bob | Bob | Zoe`).
- `REINDEX DATABASE` (4 s here) repaired all four: `pg_amcheck` was then clean
  and counts and checksums matched.

Not checked: the GIN indexes (`pg_amcheck` checks btree and heap; the trigram
index's behaviour across the two libcs was not examined), and data on a real
PVC at production size. Assume every text index is suspect after a swap, and
that a swap under load means serving wrong answers until the REINDEX finishes.

## What was measured: dump and restore

`pg_dumpall` from the alpine instance (37 MB, under 1 s), restored with `psql -f`
into a fresh `pgvector/pgvector:pg16` (5 s):

- row counts of every table identical; an md5 over every row ordered by the
  primary key (so independent of collation) was compared. The `artifacts` hash
  was first computed ordered by `path, id`, and `path` sorts differently under
  musl and glibc, so the logged alpine, swapped and restored hashes for that
  table differ for that reason alone. A re-hash ordered by `id` only
  (`supp.sh`) was run and reported a match, but its output was not saved in the
  logs and the containers were removed, so it was NOT re-run for this note.
  Use an order-independent checksum (order by the primary key only) when you
  verify your own restore;
- roles `app_ro`, `app_rw`, their grants, and all four extensions (pgcrypto, uuid-ossp,
  pg_trgm, amcheck) present;
- the only errors: `role "avaloka" already exists` and `database "avaloka"
  already exists` (the image's bootstrap objects), harmless;
- `pg_amcheck --heapallindexed` clean: every index was built under glibc.

Commands:

```bash
# old instance
pg_dumpall -U avaloka -f all.sql
# fresh instance, pgvector image, empty volume
psql -U avaloka -d postgres -f all.sql
psql -U avaloka -d avaloka -c "CREATE EXTENSION IF NOT EXISTS vector"
pg_amcheck -U avaloka -d avaloka --install-missing --heapallindexed
```

On a cluster, stop writers, dump, scale the old StatefulSet to 0, create the new
volume and StatefulSet, restore, then move the Service. Keep the old volume until
`pg_amcheck` and a row-count comparison pass. Timings above are for 261 MB and
will scale with size.

If you have already started the pgvector image on an alpine data directory:
stop writes, run `REINDEX DATABASE <db>` in every database (including
`template1` and `postgres`), then `pg_amcheck`. A dump and restore is cleaner.

## The backend

- Reads `MEMORY_L4_PGVECTOR_URL`, else `POSTGRES_URL` (`postgresql+psycopg2://`
  style URLs are accepted). Uses `psycopg` (already a dependency).
- Table `l4_episodic_insights(id, embedding vector(DIM), ts, created_at,
  session_id, notebook_id, agent_role, cell_id, artifact_ref, content)`;
  `content` is cut to 2000 characters. `DIM` is `MEMORY_L4_VECTOR_DIM`, else
  `EMBEDDING_TARGET_DIM`, else 1536; a table of another dimension disables the
  backend with a message instead of corrupting it. `vector` indexes up to 2000
  dimensions.
- HNSW with cosine ops (no training pass, no rebuild as rows arrive). A search
  reads one `session_id` key, optionally one notebook and a time window, top-k
  `MEMORY_L4_TOP_K` (default 5), and returns cosine similarity as `distance`,
  nearest first, as the Milvus code did. On pgvector 0.8 it enables
  `hnsw.iterative_scan` so a key with few rows among many users still fills its
  top-k.
- The five deletes are SQL `DELETE`s. They raise when the database is
  unreachable; a table that was never created means nothing was stored (0).
  `delete_user` matches `scope` and `scope#...` exactly (`starts_with`, not
  `LIKE`).

## Moving Layer 4 rows out of a Milvus deployment

Milvus is gone from the code, so export first with pymilvus yourself, in an
environment that has it (it is not an Avaloka dependency). This recipe was
written from the pymilvus API and **not run against a live Milvus**; the
collection name is the old default `ETL_TimeSeries`, so use your `MILVUS_COLLECTION`:

```python
import json
from pymilvus import connections, Collection
connections.connect(host="localhost", port="19530")
col = Collection("ETL_TimeSeries"); col.load()
it = col.query_iterator(
    expr="timestamp >= 0", batch_size=1000,
    output_fields=["session_id", "content", "timestamp", "notebook_id",
                   "agent_role", "cell_id", "artifact_ref"])
with open("l4_export.jsonl", "w") as out:
    while True:
        rows = it.next()
        if not rows:
            it.close()
            break
        for row in rows:
            out.write(json.dumps(row) + "\n")
```

One JSON object per line; `content` and `session_id` are required (or `user_id`
plus `thread_id`, from which the thread key is built). Then:

```bash
python scripts/l4_reembed_to_pgvector.py l4_export.jsonl --dry-run
python scripts/l4_reembed_to_pgvector.py l4_export.jsonl
```

It re-embeds `content` with the current model (the old vectors came from
whichever provider was configured then and are not copied), keeps each row's
timestamp, skips rows already present (re-running finishes an interrupted run),
and prints `read`, `invalid`, `duplicate_in_file`, `already_present`,
`inserted`, `failed`.

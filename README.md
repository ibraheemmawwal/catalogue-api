# catalogue-api

**Status:** the public demo is offline. To try the API, [run it locally](#running-it)
or [deploy your own](#deploying-your-own).

A read-only API over the book catalogue built by
[`book-data-pipeline`](https://github.com/ibraheemmawwal/book-data-pipeline).

It serves the same data two ways — **HTTP** for developers, **MCP** for AI
agents — through one repository layer, so the two cannot disagree. A test
asserts exactly that.

## Why an MCP server

The catalogue records where every book came from: which sources supplied it,
when each was last read, and where they disagreed. That makes a question
possible which a single-source book API cannot ask:

> *Who says this book was published in 1965, and does anything contradict it?*

The MCP surface exists for that, not to restate the HTTP routes in another
protocol.

```python
mcp_servers = [
    {
        "type": "url",
        "name": "book-catalogue",
        "url": "https://YOUR-HOST/mcp",
    }
]
tools = [{"type": "mcp_toolset", "mcp_server_name": "book-catalogue"}]
```

Replace `YOUR-HOST` with your own deployment. No credential — attach it and ask.

On a free tier that scales to zero, with a database that suspends when idle, the
first request after a quiet spell takes a few seconds. Subsequent ones are fast.

| Tool | Answers |
|---|---|
| `search_books` | "Find me books like…" |
| `get_book` | "Tell me everything about this one" |
| `get_series` | "What order do I read these in?" |
| `get_book_provenance` | "Where did this come from, and do sources agree?" |
| `list_contested_books` | "Which records should I not trust?" |
| `catalogue_stats` | "How complete is this data?" |
| `describe_schema` | "What can I query?" |
| `run_sql` | "How many books per decade?" — anything the tools above cannot express |

A real answer, from the catalogue on 29 December 2026:

```
get_book_provenance("The Fall of Hyperion")
  sources: goodreads, googlebooks, openlibrary
  title:       goodreads "…(Hyperion Cantos, #2)"                     -> kept "The Fall of Hyperion"
  page_count:  googlebooks 530 (edition)  vs  openlibrary 561 (work)  -> kept 530
```

"1990" and "1990-02-01" are one answer, so the year is not listed. The page
counts are, but labelled: Open Library gave a median across every edition and
Google Books counted one, so both can be right.

Disagreements are reported, not resolved. The sources are not equally reliable
— one is an unofficial scrape used only to adjudicate records where the
documented sources already conflict — so a conflict is information the caller
should see rather than something to hide behind a single confident value.

### The "Who says?" page

The service's front page, at `/`, asks the same question for people who do not
have an agent. It draws a book as a table: a row per fact, a column per source,
and a marker on the value the catalogue kept. Each fact is one of *they agree*,
*they conflict*, *both can be right* or *only one source*.

Below it is a chat, using [AI Connect](https://github.com/tensorpass/aiconnect),
that answers on the visitor's own AI account. It reads a second MCP server at
`/mcp/page`, over the same engine and the same comparison:

- **Three book tools and no SQL.** `search_books`, `compare_book_sources` and
  `list_conflicting_books`.
- **No Goodreads.** It is an unofficial scrape, so its values are dropped before
  a result is built. Anything in a tool result is something a model can repeat.
- **Nothing third-party loads with the page.** The chat's script is fetched,
  pinned by hash, when a visitor opens the chat, below a notice of where their
  questions go. The worked examples are recorded, so looking costs no database
  connection.

Of the 625 books that at least two of the page's sources describe, 181 have a
real conflict. A first count, which compared every value as text, called nearly
all of them disputed: it was setting the year a novel first appeared against the
year one paperback was printed.

`API_TENSORPASS_SITE_KEY` turns on free answers for visitors with no AI account.
It is a public key tied to one domain. Without it the chat still works for
anyone who connects an account.

### Letting an agent write SQL

The six typed tools answer the questions worth naming. `run_sql` exists for the
ones that are not worth naming — aggregates, groupings, cross-table comparisons
— and `describe_schema` exists because an agent cannot write a sensible query
against a schema it cannot see. They ship together for that reason.

It is the only place in this service where a caller supplies a query rather
than choosing a tool, and the endpoint is unauthenticated, so the boundary is
three layers deep:

1. **The parser.** A single statement, `SELECT` only, and only against nine
   catalogue tables — an allowlist, because a denylist has to anticipate every
   system view and only has to be wrong once. Rejections name the rule and the
   remedy, so an agent corrects itself instead of stopping.
2. **The transaction.** `READ ONLY` with a five-second statement timeout,
   enforced by PostgreSQL rather than by parsing.
3. **The role.** `SET LOCAL ROLE catalogue_readonly`, granted `SELECT` on those
   nine tables and nothing else.

The third layer is there because the first is the one most likely to be wrong.
The parser's first draft accepted `FROM "pg_authid"`, `FROM /*x*/ pg_authid`,
`FROM books, pg_authid` and `SELECT version()` — a quoted identifier, a
comment, the second entry in a comma list, and a query reading no table at all.
Each is now a test, and the role is what would have contained them.

Provision the role once per database, including locally:

```bash
psql "$API_DATABASE_URL" -f scripts/sql/readonly_role.sql
```

Without it `run_sql` fails closed and says so. Running with the service's own
grants because the restricted role is missing is the silent downgrade the layer
exists to prevent.

Three things shape the tool design:

- **Responses are sized for a context window.** Null fields are dropped, subject
  lists truncate with a remainder count, and search returns a projection. An
  unnecessary field is not a few bytes once — it is a cost on every call.
- **No cursors.** An agent threading an opaque token across turns loses its
  place. `search_books` reports that more matches exist and suggests narrowing,
  which is something a model can act on.
- **Errors are instructions.** "No book with ISBN 9780000000000 — use
  search_books to find its identifier" continues the agent's turn; a bare 404
  ends it.

## HTTP

| Route | Purpose |
|---|---|
| `GET /live` `/ready` `/health` | Probes; liveness touches no database |
| `GET /v1/books` | Filterable, keyset-paginated collection |
| `GET /v1/books/search` | Full-text search with a fuzzy fallback |
| `GET /v1/books/{isbn13}` | One book by canonical identity |
| `GET /v1/series/{id}` | A series and its books in reading order |
| `GET /v1/stats` | Coverage and provenance statistics |

Errors are RFC 9457 `application/problem+json`.

### Pagination

Keyset on `(lower(title), id)`, not offset. The pipeline writes while the API
reads, and under `OFFSET n` a row inserted earlier in the sort order shifts
everything after it — a client paging through sees a book twice or misses one,
with no error either time.

Sorting by publication year would have been the obvious choice and is unusable:
about a third of the catalogue has no year, and NULLs cannot anchor a cursor.

### Search

`websearch_to_tsquery` against the pipeline's generated `search_vector`, falling
back to trigram similarity when full text finds nothing at all. Ranks are
`numeric`, rounded before ordering, and never pass through a float — a rank that
shifts in its last bits names a row that does not exist, and the page boundary
then skips or repeats.

## Schema ownership

This service owns no migrations. The pipeline creates the tables; this API only
selects from them, and pins the columns it reads in a contract checked at
startup. `/ready` fails with the missing column named, rather than a 500 on one
endpoint in production days later.

Integration tests apply the pipeline's own migrations at a pinned tag. A schema
reconstructed from the contract would have no `pg_trgm` — so the trigram
operator the author and series filters use would not parse — and no generated
`search_vector`. The two features most likely to break are the two a
reconstruction cannot reproduce.

## Running it

```bash
uv sync --all-groups
cp .env.example .env        # then fill in API_DATABASE_URL
uv run catalogue-api        # http://localhost:8000/docs
```

`.env` is read for local runs only and is gitignored. A deployed service does
not use it: its database URL comes from Secret Manager, because a credential set
as a plain Cloud Run environment variable is readable by anyone with console
access and appears in `gcloud run services describe`.

Tests ignore `.env` entirely — otherwise whether the suite passes would depend on
an untracked file on one machine.

```bash
docker build -f docker/api.Dockerfile -t catalogue-api .
docker run -p 8000:8000 -e API_DATABASE_URL=postgresql://... catalogue-api
```

## Deploying

`deploy/` holds the target, `scripts/deploy.sh` runs the sequence. It builds an
image, starts it on a URL serving no traffic, runs the smoke script against it,
and promotes only if that passes — so a broken build leaves production where it
was and the candidate up for inspection.

```bash
cp deploy/target.env.example deploy/target.env   # pick a cloud, fill in its names
scripts/deploy.sh --check                        # what it needs, and what is missing
scripts/deploy.sh v1.2.7
```

`--check` prints the target's requirements and then verifies the account behind
them — cli present and authenticated, registry created, secret stored, service
account real. It runs before every deploy too, because a missing secret found
after an image has been built is the same error discovered at the most
expensive moment.

Google Cloud Run is implemented, and is what the public demo ran on. AWS App
Runner is implemented and unverified. Azure Container Apps has requirements and
preflight only. See `deploy/README.md` for the six-function contract and what
each target needs.

## Deploying your own

The awkward step is not the service, it is the data: this API is read-only and
owns no migrations, so it needs a database that already has the pipeline's
schema and some rows in it.

**1. A database.** Any PostgreSQL 16+ with `pg_trgm` available. Neon's free
tier is what the demo ran on.

**2. The schema.** From
[book-data-pipeline](https://github.com/ibraheemmawwal/book-data-pipeline), at
the tag this repository pins — `PIPELINE_SCHEMA_REF` in
`tests/integration/conftest.py`:

```bash
git clone --branch v2.2 https://github.com/ibraheemmawwal/book-data-pipeline
cd book-data-pipeline
PIPELINE_DATABASE_URL='postgresql+psycopg://...' uv run alembic upgrade head
```

**3. Rows.** The pipeline's own discovery reads a multi-gigabyte Open Library
dump, which is right for a real run and wrong for seeding a demo.
`scripts/build_seed_manifest.py` asks Open Library's search API for a bounded
set instead and writes the manifest the pipeline already consumes. A few
hundred polite requests once, not a recurring job.

**4. The read-only role**, which the `run_sql` MCP tool switches to. Apply it
to every environment, including local — it is idempotent:

```bash
psql "$DATABASE_URL" -f scripts/sql/readonly_role.sql
```

**5. Then the service**, as above. Two things that will bite otherwise:

- `API_MCP_ALLOWED_HOSTS` must name **every** hostname the service answers on,
  including the deploy candidate's. The MCP transport refuses anything else
  with 421, and the SDK supports wildcards for ports but not for hosts. A
  hostname nobody adds is an MCP endpoint quietly broken there and nowhere
  else.
- The database URL belongs in the target's secret manager, referenced by name.
  Set as a plain environment variable it is readable by anyone with console
  access and appears in every `describe`.

## Development

```bash
uv run ruff check . && uv run mypy src/    # gates
uv run pytest tests/unit/                  # fast
uv run pytest tests/integration/           # needs Docker
./scripts/coverage.sh                      # combined gate, 98%
```

Integration tests clone the pipeline at `PIPELINE_SCHEMA_REF` and apply its
migrations to a throwaway container. Point `PIPELINE_LOCAL_PATH` at a working
copy to skip the clone.

The coverage gate is on the combined report. The repository layer is SQL, and
SQL is only meaningfully covered by running it — a unit-only gate would either
fail honestly or be lowered until it meant nothing.

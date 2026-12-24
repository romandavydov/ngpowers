# Typesense Reference (Full-Text & Vector Search)

Load this reference ONLY when targeting Typesense collections, search queries, or reindexing workflows (REST/JSON API, not SQL).

## 1. Schema Design & Field Discipline

- **Explicit schemas in production:** MUST define explicit collection field schemas (`name`, `type`, `facet`, `index`, `optional`) instead of relying on auto-schema inference (prevents silent type mismatches such as IDs parsed as integers).
- **Minimal facets:** Set `facet: true` ONLY on fields rendered as UI facet counts; unnecessary faceting wastes RAM and indexing CPU.
- **Identifiers & codes:** For SKUs, part numbers, or paths containing punctuation, declare `token_separators` (e.g., `[".", "-", "/"]`) so substrings are tokenized and searchable.
- **Immutability:** Most field definitions are immutable after collection creation; type or attribute changes require creating a new collection and swapping via alias.

## 2. Filtering & Query Security

- **Indexed filter fields:** Ensure every field used in `filter_by` has the matching scalar/array type (`string`, `int32`, `bool`, `geopoint`, `string[]`). Use exact match `:=` for IDs/enums and explicit parentheses around `&&` / `||` expressions.
- **Filter injection defense:** MUST validate, allow-list, or escape untrusted user input before interpolating into `filter_by` or `sort_by` strings (prevent malformed expressions or boolean filter bypasses).
- **Scoped Search API keys (critical):** MUST NOT expose the `admin_api_key` to browsers, mobile clients, or untrusted callers. Mint short-lived, server-side **Scoped Search API Keys** embedding mandatory tenant isolation (`{"filter_by": "tenant_id:=<id>"}`). Note that Typesense wraps key filters and query filters together with `&&` - verify curation/pinned-hit rules under scoped keys.

## 3. Zero-Downtime Reindexing (Aliases)

MUST NOT drop, truncate, or rebuild a live production collection in place:

1. Create a versioned collection (e.g., `products_v2`) with the updated explicit schema.
2. Bulk-import all documents into `products_v2` and verify document count/sample queries.
3. Atomically flip the production **Collection Alias** (`products -> products_v2`) via the Aliases API (`PUT /aliases/products`).
4. Delete the superseded collection (`products_v1`) only after verification passes.

## 4. Bulk JSONL Import

- **Avoid single-document HTTP loops** for large backfills or syncs.
- Use `POST /collections/{collection}/documents/import?action=upsert` with **JSONL** (newline-delimited JSON) in chunks of **2,000-5,000 documents** (tune by payload size).
- Pick `action` explicitly: `create` (fresh empty collection, fails on duplicate ID), `upsert` (create or full replace), or `update` (partial document update).
- Check every JSONL response line for `{"success": false, "error": "..."}` - HTTP `200` does NOT guarantee every document succeeded.

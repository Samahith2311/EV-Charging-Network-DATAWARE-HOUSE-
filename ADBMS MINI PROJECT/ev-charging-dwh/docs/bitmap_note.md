# Bitmap indexes: what they are and what MongoDB offers instead

## What a bitmap index is
A bitmap index keeps, for each distinct value of a column, one bit-vector with one bit per row.
For `status` over 8 rows:

| row | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| `status = completed` | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 |
| `status = failed`    | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| `status = interrupted` | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 |

`status = failed AND is_weekend = true` becomes one bitwise AND of two vectors; `OR` and `NOT` are
bitwise too. Counting matches is a popcount, with no row access.

## Why it suits low-cardinality columns
Size is (distinct values x rows) bits, and vectors compress very well when values repeat
(run-length encoding). So bitmaps are small and fast for columns with few distinct values, such as
`status` (4), `connector_type` (5), `is_weekend` (2), `is_peak_hour` (2). They are poor for
high-cardinality columns (`station_id`, `start_time`): thousands of sparse vectors, and heavy
locking on updates, which is why they belong in read-mostly warehouses.

## Reality check: MongoDB and PostgreSQL
Neither has a persistent bitmap index (Oracle and some column stores do).
PostgreSQL builds bitmaps at query time (`Bitmap Index Scan` + `BitmapAnd`) from ordinary B-tree
indexes. MongoDB stores no bitmaps and rarely combines indexes at all, so the equivalent is to
make **one** index cover the combination of filters.

## MongoDB equivalents, with evidence
Query on `charging_sessions` (75,000 docs; 168 matches), same filter every time:
`{status: "failed", connector_type: "DC_CCS2"}`, measured with `explain("executionStats")`:

| # | Index setup | Stages | keys examined | docs examined | returned |
|---|---|---|---|---|---|
| 0 | none | COLLSCAN | 0 | 75,000 | 168 |
| 1 | two single-field indexes (`status`, `connector_type`) | FETCH + IXSCAN (one index only) | 872 | 872 | 168 |
| 2 | compound `(connector_type, status)` | FETCH + IXSCAN | 168 | 168 | 168 |
| 3 | partial `connector_type` where `status in (failed, interrupted)` | FETCH + IXSCAN | 329 | 329 | 168 |

What this shows:
- **Index intersection (row 1) is not a bitmap AND.** The planner had two usable single-field
  indexes, picked one (rejected plans: 1) and filtered the rest after fetching: 872 documents
  fetched for 168 results. There is no `AND_SORTED`/`AND_HASH` stage in the winning plan.
- **A compound index is the practical bitmap-AND (row 2).** Both predicates are resolved inside the
  index: documents fetched equals documents returned.
- **A partial index (row 3)** indexes only the rare non-completed rows (about 2.5% of sessions), so
  it is tiny and acts like the bit-vector of `status in (failed, interrupted)`.

## What this project uses
Defined in `db/schema.py`:
- `(status, start_time)` and `(station_city, connector_type)`: compound indexes for
  low-cardinality filters.
- `start_time_noncompleted`: partial index on `failed / interrupted / in_progress` sessions.
- `(connector_id, status)` partial: fault lookups.
- Pre-aggregated views (`mv_*`) for counts by status, city, connector type.

Rule of thumb: put the low-cardinality equality columns first only when queries always filter on
them; put the most selective or range column (`start_time`) last.

## Reproduce
Copy a few fields to a scratch collection (`$project` + `$out`), create each index set, and run
`db.command({"explain": {"find": "xb", "filter": {...}}, "verbosity": "executionStats"})`.

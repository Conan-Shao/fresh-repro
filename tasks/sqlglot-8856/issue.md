# sqlite: `a IS b` with a non-NULL right side is written unchanged for duckdb and postgres

**Fully reproducible code snippet**

```python
import sqlglot, duckdb

sqlglot.transpile("SELECT a IS b, a IS NOT b FROM t", read="sqlite", write="duckdb")[0]
# SELECT a IS b, NOT a IS b FROM t

con = duckdb.connect()
con.execute("CREATE TABLE t(a INT, b INT); INSERT INTO t VALUES (1, 1), (1, NULL), (NULL, NULL)")
con.execute("SELECT a IS b, NOT a IS b FROM t")
# duckdb.ParserException: syntax error at or near "b"
```

In SQLite, `IS` and `IS NOT` compare any two values and treat NULLs as equal (the query above returns `(1, 0), (0, 1), (1, 0)` there). The SQLite reader builds `exp.Is` with the column on the right, and the DuckDB and Postgres writers print it as `a IS b`, which those dialects only accept with `NULL`, `TRUE`, `FALSE` or `UNKNOWN` on the right. The output is the same for literals (`SELECT 2 IS 2`).

Expected: when the right side of SQLite's `IS` is anything other than one of those keywords, read it as a null-safe comparison, giving `a IS NOT DISTINCT FROM b` / `NOT a IS NOT DISTINCT FROM b` (or `a IS DISTINCT FROM b`) for DuckDB and Postgres.

Seen on main (30.27.1.dev1, 5c101a2); DuckDB 2.0.0, SQLite 3.53.1.

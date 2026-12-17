# simplify casts DATE + INTERVAL '12' HOUR to DATE, so the time is lost and WHERE filters change

`simplify` folds a date literal plus an hour, minute or second interval into `CAST('<date> hh:mm:ss' AS DATE)`, so the time part is lost. In `optimize()` a projection is fine, because `annotate_types` gives the `Add` a TIMESTAMP type first. But `pushdown_predicates` calls `simplify` on WHERE and ON conditions before types are annotated, so filters return different rows. Checked on main (f5b22c1d2), read and write dialect `duckdb`, results from DuckDB 1.5.6.

```python
import duckdb
from sqlglot import parse_one
from sqlglot.optimizer import optimize
from sqlglot.optimizer.simplify import simplify

con = duckdb.connect()
con.execute("CREATE TABLE t (ts TIMESTAMP)")
con.execute("INSERT INTO t VALUES (TIMESTAMP '2024-01-31 06:00:00'), (TIMESTAMP '2024-01-31 18:00:00')")

sql = "SELECT t.ts FROM t AS t WHERE t.ts < DATE '2024-01-31' + INTERVAL '12' HOUR"
opt = optimize(sql, schema={"t": {"ts": "TIMESTAMP"}}, dialect="duckdb").sql("duckdb")
print(opt)
print(con.sql(sql).fetchall(), "->", con.sql(opt).fetchall())

print(simplify(parse_one("SELECT DATE '2024-01-31' + INTERVAL '12' HOUR AS x", read="duckdb")).sql("duckdb"))
```

```
SELECT "t"."ts" AS "ts" FROM "t" AS "t" WHERE "t"."ts" < CAST('2024-01-31 12:00:00' AS DATE)
[(datetime.datetime(2024, 1, 31, 6, 0),)] -> []
SELECT CAST('2024-01-31 12:00:00' AS DATE) AS x
```

Expected `CAST('2024-01-31 12:00:00' AS TIMESTAMP)`. The 06:00 row should match, but the DATE cast turns the bound into 2024-01-31 00:00.

Other dialects hit the same path. MySQL `WHERE ts < DATE_ADD(DATE '2024-01-31', INTERVAL 12 HOUR)`, Spark `WHERE ts < DATE '2024-01-31' + INTERVAL 12 HOUR` and Snowflake `WHERE ts < DATEADD(HOUR, 12, TO_DATE('2024-01-31'))` all become `ts < CAST('2024-01-31 12:00:00' AS DATE)`. Postgres is not affected.

Cause: in `_simplify_binary`, adding `relativedelta(hours=12)` to a `date` returns a `datetime`. When the expression has no temporal type, the target type comes from `extract_type(a)`, which is DATE, so `date_literal` writes a DATE cast.

Possible fix: when the folded value is a `datetime` and the target type is DATE, drop the target type so `date_literal` falls back to DATETIME (TIMESTAMP in DuckDB, DATETIME in MySQL). I tried this locally on the three `date_literal` calls in `_simplify_binary`. The queries above then match DuckDB, day, month and year intervals still fold to DATE as before, and the full test suite has no new failures.

Docs: a date plus an interval with a time part is a timestamp in DuckDB (https://duckdb.org/docs/stable/sql/functions/date), PostgreSQL (`date '2001-09-28' + interval '1 hour'`, https://www.postgresql.org/docs/current/functions-datetime.html) and MySQL (DATE_ADD returns DATETIME when the unit has time parts, https://dev.mysql.com/doc/refman/8.4/en/date-and-time-functions.html#function_date-add).

# sqlite: CAST(x AS DATETIME/TIMESTAMP/TIME) is generated verbatim, which SQLite treats as a numeric cast

**Fully reproducible code snippet**

SQLite has no date/time storage classes, so `CAST(x AS DATETIME)` has NUMERIC affinity: `CAST('2014-09-01' AS DATETIME)` evaluates to the integer 2014. The sqlite generator already renders `CAST(x AS DATE)` as `DATE(x)`, but `DATETIME`, `TIMESTAMP` and `TIME` casts are emitted unchanged. This changes results after optimization, because `canonicalize` inserts such a cast when a string literal is compared with a `DATETIME` column.

```python
from sqlglot import parse_one
from sqlglot.optimizer import optimize

schema = {"users": {"last_access": "DATETIME"}}
sql = "SELECT COUNT(*) FROM users WHERE last_access > '2014-09-01'"
print(optimize(parse_one(sql, read="sqlite"), schema=schema, dialect="sqlite").sql(dialect="sqlite"))
```

Actual (main at f0b4347):

```
SELECT COUNT(*) AS "_col_0" FROM "users" AS "users" WHERE "users"."last_access" > CAST('2014-09-01' AS DATETIME)
```

In SQLite that is `last_access > 2014`, and text sorts after any integer, so every row matches. On the BIRD Mini-Dev `codebase_community` database the original query returns 5,146 and the optimized one 40,325.

Expected: `DATETIME('2014-09-01')` (and `TIME(x)` for `TIME`), mirroring the existing `DATE(x)` case in `SQLiteGenerator.cast_sql`.

Notes: adding `DATETIME`/`TIMESTAMP`/`TIMESTAMPNTZ` → `DATETIME(x)` and `TIME` → `TIME(x)` in `cast_sql` fixes it; one expectation in `tests/dialects/test_dialect.py` (`CAST(a AS DATETIME)` → sqlite) changes accordingly. I have this on a branch with tests and can open a PR if that is preferred.

**Official Documentation**

SQLite datatypes and CAST affinity rules (a type name that is not TEXT/REAL/INTEGER/BLOB gets NUMERIC affinity): https://www.sqlite.org/datatype3.html#affinity_name_examples and https://www.sqlite.org/lang_expr.html#castexpr. Date/time functions: https://www.sqlite.org/lang_datefunc.html.

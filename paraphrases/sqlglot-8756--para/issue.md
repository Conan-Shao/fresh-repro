# CROSS JOIN inputs yielding multiple grouped rows or filtered to zero rows are dropped by the optimizer

**Prior to submitting an issue**
- Source and target dialect: `duckdb`.
- Confirmed on the latest `main` branch (`b994fa759bb85182ae4a589c1d01973829236047`) alongside DuckDB 2.0.0. Rather than an official SQLGlot release, this was tested against a local checkout of the source repository.

Even in cases where the right-hand input of an unreferenced CROSS JOIN generates multiple groups or evaluates to an empty set, it still gets stripped out. Because `LIMIT 1` is absent from all of the broken queries shown below, these represent distinct scenarios from #8750.

**Self-contained reproduction script**

```python
import duckdb
import sqlglot
from sqlglot.optimizer import optimize

con = duckdb.connect(':memory:')
con.execute('CREATE TABLE x(a INT); INSERT INTO x VALUES (1)')
con.execute('CREATE TABLE y(a INT); INSERT INTO y VALUES (1), (2)')
schema = {'x': {'a': 'INT'}, 'y': {'a': 'INT'}}

for rhs in [
    'SELECT 1 AS b WHERE FALSE',
    'SELECT COUNT(*) AS b FROM y HAVING FALSE',
    'SELECT 1 AS b LIMIT 0',
    'SELECT 1 AS b OFFSET 1',
    'SELECT COUNT(*) AS b FROM y GROUP BY y.a',
    'SELECT COUNT(*) AS b FROM y WHERE FALSE',  # one-row control
    'SELECT 1 AS b',                          # one-row control
]:
    sql = 'SELECT x.a FROM x CROSS JOIN (' + rhs + ') AS z'
    optimized = optimize(
        sqlglot.parse_one(sql, read='duckdb'), schema=schema, dialect='duckdb'
    ).sql(dialect='duckdb')
    print(rhs)
    print('original:', con.execute(sql).fetchall())
    print('optimized:', con.execute(optimized).fetchall())
con.close()
```

Observed output:

```text
SELECT 1 AS b WHERE FALSE
original: []
optimized: [(1,)]
SELECT COUNT(*) AS b FROM y HAVING FALSE
original: []
optimized: [(1,)]
SELECT 1 AS b LIMIT 0
original: []
optimized: [(1,)]
SELECT 1 AS b OFFSET 1
original: []
optimized: [(1,)]
SELECT COUNT(*) AS b FROM y GROUP BY y.a
original: [(1,), (1,)]
optimized: [(1,)]
SELECT COUNT(*) AS b FROM y WHERE FALSE
original: [(1,)]
optimized: [(1,)]
SELECT 1 AS b
original: [(1,)]
optimized: [(1,)]
```

Expected behavior: row outputs from the original and optimized queries must match, preserving duplicate rows. For the four cases where the right-hand input is empty, the overall output must remain empty. For the grouped aggregation, both instances of `(1,)` need to be preserved. Serving as single-row control cases, the final two queries already match as expected.

Running `eliminate_joins` by itself triggers the exact same five discrepancies. Currently, `_has_single_output_row` approves every SELECT lacking a FROM clause as well as any projection made up exclusively of aggregate expressions, ignoring the effects of OFFSET, LIMIT 0, grouping, or filtering. Because an ungrouped scalar aggregation over an empty input still yields a single row, any resolution needs to keep that control case working.

This was verified independently of the open fixes for DISTINCT-ON and LIMIT-1. In accordance with the CONTRIBUTING guidelines, I am sharing the reproduction case first and have not yet submitted a separate PR addressing these scenarios.

**Reference Documentation**
- [DuckDB GROUP BY](https://duckdb.org/docs/2.0/sql/query_syntax/groupby)
- [DuckDB LIMIT and OFFSET](https://duckdb.org/docs/2.0/sql/query_syntax/limit)

AI disclosure: DeepSeek and Codex assisted with investigating this issue. The snippet and results shown above were run using a live DuckDB instance and the exact git commit noted earlier.

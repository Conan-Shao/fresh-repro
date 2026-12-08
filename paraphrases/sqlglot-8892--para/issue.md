# duckdb: underscore not surrounded by two digits is parsed as a digit separator by the tokenizer (`SELECT 1__2` turns into 12)

While running DuckDB's sqllogictest suite (`test/sql/parser/digit_separators.test`) with the DuckDB reader in SQLGlot and checking the outcome against a [formalization](https://github.com/AlexanderNenninger/substrait-lean) of selected DuckDB SQL semantics, I came across this discrepancy. This is a corner case.

In DuckDB, an underscore acts as a digit separator strictly when flanked by two digits. In any other position, the numeric literal terminates and the remaining characters form an implicit alias. Because the tokenizer in SQLGlot strips out all underscores encountered while scanning a number, the resulting values of certain queries are altered.

## Minimal reproducible example

Input and output dialect: `duckdb`.

```python
import duckdb, sqlglot
print("sqlglot", sqlglot.__version__, "duckdb", duckdb.__version__)
con = duckdb.connect()
for s in ["SELECT 1__2", "SELECT 1._5", "SELECT 1_000", "SELECT 1_", "SELECT 1e_5"]:
    try:
        d = con.execute(s); dr = (d.fetchall(), [c[0] for c in d.description])
    except Exception as e:
        dr = f"ERROR {e}".splitlines()[0]
    try:
        g = repr(sqlglot.parse_one(s, read="duckdb").sql("duckdb"))
    except Exception as e:
        g = f"ERROR {e}"
    print(f"{s!r:16} DuckDB: {dr}   SQLGlot: {g}")
```

Result using sqlglot 30.29.0 (identical on 30.22.0, as well as when using the `sqlglotrs` tokenizer), DuckDB 1.4.1, and Python 3.13:

```
sqlglot 30.29.0 duckdb 1.4.1
'SELECT 1__2'    DuckDB: ([(1,)], ['__2'])   SQLGlot: 'SELECT 12'
'SELECT 1._5'    DuckDB: ([(Decimal('1'),)], ['_5'])   SQLGlot: 'SELECT 1.5'
'SELECT 1_000'   DuckDB: ([(1000,)], ['1000'])   SQLGlot: 'SELECT 1000'
'SELECT 1_'      DuckDB: ([(1,)], ['_'])   SQLGlot: 'SELECT 1'
'SELECT 1e_5'    DuckDB: ([(1,)], ['e_5'])   SQLGlot: 'SELECT 1e5'
```

To match DuckDB, the expected behavior is: `SELECT 1__2` should be `SELECT 1 AS __2`, `SELECT 1._5` should be `SELECT 1. AS _5`, `SELECT 1_` should be `SELECT 1 AS _`, and `SELECT 1e_5` should be `SELECT 1 AS e_5`. Meanwhile, `1_000` already works as intended.

## Official Documentation

- Underscores within numeric literals in DuckDB: https://duckdb.org/docs/stable/sql/data_types/literal_types#underscores-in-numeric-literals
- Test suite in DuckDB covering this behavior: https://github.com/duckdb/duckdb/blob/v1.4.1/test/sql/parser/digit_separators.test

## Root cause

In `sqlglot/tokenizer_core.py`, the `_scan_number` method accepts every `_` whenever `numbers_can_be_underscore_separated` is enabled (`elif self._peek == "_" and numbers_can_be_underscore_separated`). Enforcing that a digit must both precede and follow the underscore would align the behavior with DuckDB. Note that ClickHouse also uses this setting, though I have not verified what its specification requires.

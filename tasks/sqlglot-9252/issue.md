# Postgres: |/ and ||/ bind tighter than + and *, so |/ 16 + 9 becomes SQRT(16) + 9

The Postgres prefix operators `|/` (square root) and `||/` (cube root) bind tighter than `+` and `*` in sqlglot, which changes results.

```python
from sqlglot import transpile
transpile("SELECT |/ 16 + 9, ||/ 27 + 37, |/ 16 * 4", read="postgres", write="postgres")
# ['SELECT SQRT(16) + 9, CBRT(27) + 37, SQRT(16) * 4']
# expected ['SELECT SQRT(16 + 9), CBRT(27 + 37), SQRT(16 * 4)']
```

On Postgres 17:
- `SELECT |/ 16 + 9, ||/ 27 + 37, |/ 16 * 4` returns `5|4|8`.
- The transpiled `SELECT SQRT(16) + 9, CBRT(27) + 37, SQRT(16) * 4` returns `13|40|16`.

DuckDB gets the same wrong output.

Postgres gives prefix operators the "any other operator" precedence, which is looser than `+`, `-`, `*`, `/` and tighter than comparisons, so `|/ 25 < 6` is `SQRT(25) < 6`. `UNARY_PARSERS` in `parser.py` parses the operand of `PIPE_SLASH` and `DPIPE_SLASH` with `_parse_unary`. Only the Postgres tokenizer emits those tokens.

Docs: https://www.postgresql.org/docs/current/sql-syntax-lexical.html#SQL-PRECEDENCE

# Snowflake to DuckDB: overlapping Base64 alphabets corrupt encode/decode results

The Snowflake-to-DuckDB Base64 translation uses nested `REPLACE` calls for custom alphabets. A later replacement can rewrite a character introduced by an earlier one, changing encoded data or making valid input fail to decode.

Reproduced on main `5c101a25e72157347994156a497b590d02c4296d` with Python 3.13 and DuckDB 2.0.0:

```python
import duckdb
from sqlglot import transpile

source = "SELECT BASE64_DECODE_BINARY('-_8+', '-_+')"
target = transpile(source, read="snowflake", write="duckdb")[0]
print(target)
print(duckdb.sql(target).fetchall())
```

Generated SQL:

```sql
SELECT FROM_BASE64(REPLACE(REPLACE(REPLACE('-_8+', '-', '+'), '_', '/'), '+', '='))
```

Expected binary result: `bytes.fromhex('fbff')`. The standard encoding is `+/8=`; using alphabet `-_+` gives `-_8+`.

Actual: the replacements produce `=/8=`, and DuckDB raises `ConversionException` for invalid Base64. Encoding also has this problem: alphabet `/+=` turns standard `+/8=` into `++8=` instead of `/+8=`.

A simultaneous character mapping avoids the collision:

```sql
SELECT FROM_BASE64(TRANSLATE('-_8+', '-_+', '+/='))
```

This returns the expected bytes in DuckDB. The existing custom-alphabet test uses `U25vd2ZsYWtl`, which contains none of the changed characters, so it does not exercise this behavior.

Snowflake documents the alphabet's positional mapping and requires the same alphabet for encoding and decoding: https://docs.snowflake.com/en/sql-reference/functions/base64_encode and https://docs.snowflake.com/en/sql-reference/functions/base64_decode_binary.

A focused candidate patch with regression tests is available at https://github.com/Sarbajit-Sengupta/sqlglot/commit/96b801b. Both dialect test modules pass (175 tests), and a separate Python-standard-library oracle passed 131 DuckDB execution checks covering partial/default/overlapping alphabets, all 256 byte values, UTF-8, empty input and NULLs. Snowflake itself was not executed.

Disclosed: this report, patch and checks were prepared by OpenAI Codex for the account owner. Opening an issue first as requested for new contributors in CONTRIBUTING.md.

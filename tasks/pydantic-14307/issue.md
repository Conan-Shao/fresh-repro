# ByteSize float conversion changes exact byte counts and affects field bounds

### Initial Checks

- [x] I confirm that I'm using Pydantic V2

### Description

`ByteSize` converts the numeric part of a unit-bearing string through `float` before multiplying and truncating to an integer. This loses bytes even for ordinary decimal values: `1.005 KB` validates as 1004 instead of 1005. Exact integers above 2**53 also lose precision when a unit is present.

The changed byte count affects validation constraints. With `Field(le=1004)`, `1.005 KB` is accepted even though it represents 1005 bytes. Conversely, `Field(ge=1005)` rejects that valid value. Python and JSON validation both reproduce the conversion error on current main (`fa156283`).

Examples of actual and expected byte counts:

| Input | Actual | Expected |
| --- | ---: | ---: |
| `1.005 KB` | 1004 | 1005 |
| `1.003 KB` | 1002 | 1003 |
| `9007199254740993 B` | 9007199254740992 | 9007199254740993 |
| `9007199254740993 KB` | 9007199254740992000 | 9007199254740993000 |

I have a [focused patch](https://github.com/krish-goradia/pydantic/commit/e4670a5) that computes the scaled byte count using exact integer ratios, preserves fractional-byte truncation and the existing overflow check, and adds regression tests for both input modes and field bounds. All 31 ByteSize tests pass with the correction. May I be assigned this issue to submit the patch under the contribution guidelines?

AI assistance: this investigation, proposed patch, tests, and report were prepared with Codex assistance.

### Example Code

```python
from pydantic import BaseModel, ByteSize, Field


class Size(BaseModel):
    value: ByteSize


class LimitedSize(BaseModel):
    value: ByteSize = Field(le=1004)


print(Size(value='1.005 KB').value)  # 1004; expected 1005
print(Size.model_validate_json('{"value":"1.005 KB"}').value)  # also 1004
print(LimitedSize(value='1.005 KB'))  # accepted; expected ValidationError
print(Size(value='9007199254740993 B').value)  # loses one byte
```

### Python, Pydantic & OS Version

```text
             pydantic version: 2.15.0a0+dev
        pydantic-core version: 2.50.0
          pydantic-core build: profile=release pgo=false
               python version: 3.11.15 (main, Mar  3 2026, 00:52:57) [Clang 21.0.0 (clang-2100.0.123.102)]
                     platform: macOS-26.6.2-arm64-arm-64bit
             related packages: email-validator-2.4.0 typing_extensions-4.16.0
                       commit: fa15628
```

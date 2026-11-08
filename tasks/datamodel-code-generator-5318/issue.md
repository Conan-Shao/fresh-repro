# An allOf of an integer enum and an enum with a string value writes an IntEnum that fails at import

## Summary

An `allOf` of an integer enum and an enum that holds a string writes an `IntEnum` with the string member, which fails at import.

## Schema (`api.yaml`)

```yaml
openapi: 3.1.0
info: {title: t, version: "1"}
paths: {}
components:
  schemas:
    A: {type: integer, enum: [1, 2]}
    B: {enum: [1, "bad"]}
    Merged: {allOf: [{$ref: "#/components/schemas/A"}, {$ref: "#/components/schemas/B"}]}
    H: {type: object, properties: {m: {$ref: "#/components/schemas/Merged"}}}
```

## Command

```
datamodel-codegen --input api.yaml --input-file-type openapi --output-model-type pydantic_v2.BaseModel --output model.py
python -c "import model"
```

## Actual

```python
class Merged(IntEnum):
    integer_1 = 1
    integer_2 = 2
    int_1 = 1
    bad = 'bad'
```

```
ValueError: invalid literal for int() with base 10: 'bad'
```

0.86.0 writes the same class. `--intersect-allof-keywords` does not change it.

## Expected

The module imports: the merged class leaves out members it cannot hold (as it leaves out a `None` member), or uses a base that holds every member.

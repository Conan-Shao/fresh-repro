# --read-only-write-only-model-type: an inline object inside root properties that separates into variants throws NotADirectoryError

## Overview

When `--read-only-write-only-model-type` is set (to either `request-response` or `all`), the generation process crashes with `NotADirectoryError` if an inline object placed immediately inside the root document's `properties` needs to be separated into read and write variants. Placing the exact same object inside a property of a `$defs` model works fine. This error occurs across all output model types, regardless of whether `--dedupe-request-response-variants` is enabled.

Confirmed on main at commit 463f126fd. The open fixes for request-response (#5208, #5209, #5210) have no effect on this behavior.

## Input Schema

`root_inline.json`:

```json
{"type":"object","properties":{"p":{"type":"object","properties":{"id":{"type":"string","readOnly":true},"name":{"type":"string"}}}}}
```

## Invocation

```
datamodel-codegen --input root_inline.json --input-file-type jsonschema --read-only-write-only-model-type request-response --output model.py
```

## Current Behavior

```
NotADirectoryError: [Errno 20] Not a directory: '<directory of the input>/root_inline.json/p'
```

At the bottom of the stack trace, execution flows through `parse_object_fields` → `parse_item` → ... → `_get_ref_body_from_remote` → `_load_ref_data_from_path` → `_read_parser_source_data_from_path`, attempting to treat `root_inline.json/p` as a filesystem path.

Using `--read-only-write-only-model-type all` produces the identical error, as does specifying `--output-model-type pydantic_v2.dataclass`, `dataclasses.dataclass`, `typing.TypedDict`, or `msgspec.Struct`. Omitting `--read-only-write-only-model-type` allows the schema to successfully produce `P` (containing fields `id` and `name`) alongside `Model` (containing field `p`).

## Desired Behavior

Code generation completes without errors. `P` is divided into a request version (with field `name`) and a response version (with fields `id` and `name`), while `Model` becomes `ModelRequest`/`ModelResponse` with their respective `p` fields referencing the corresponding variant. This matches the output produced when that same object is nested inside a property of a model defined under `$defs`:

```json
{"$defs":{"H":{"type":"object","properties":{"p":{"type":"object","properties":{"id":{"type":"string","readOnly":true},"name":{"type":"string"}}}}}},"type":"object","properties":{"h":{"$ref":"#/$defs/H"}}}
```

From that schema, the tool outputs `P1Request`/`P1Response` (or `PRequest`/`PResponse` when `--dedupe-request-response-variants` is passed), `HRequest`/`HResponse`, and `ModelRequest`/`ModelResponse`.

# Subclass of a `@deprecated` model is marked `deprecated` in its JSON Schema, and `json_schema_extra` can't opt out

## Initial Checks

- [x] I confirm that I'm using Pydantic V2

## Description

`GenerateJsonSchema._update_class_schema` marks a model deprecated with `hasattr(cls, '__deprecated__')`. `hasattr` walks the MRO, so every subclass of a `@deprecated` model gets `"deprecated": true` too.

That doesn't match runtime behaviour. Under PEP 702 a subclass warns once, when it's defined; instantiating or validating it doesn't warn. Only the decorated class is treated as deprecated.

The flag is also set after `json_schema_extra` is applied, so a subclass can't clear it with `json_schema_extra={"deprecated": False}`.

We hit this in [OvertureMaps/schema#757](https://github.com/OvertureMaps/schema/pull/757), where we now strip the inherited flag in a `GenerateJsonSchema` subclass. That workaround also erases a `deprecated` a subclass sets on purpose through `json_schema_extra`, so we'd rather it were fixed here.

Checking `'__deprecated__' in cls.__dict__` and setting the key only if `json_schema_extra` hasn't already set it would fix both.

## Example Code

```python
import warnings

from pydantic import BaseModel, ConfigDict
from typing_extensions import deprecated


@deprecated("Use NewModel instead.")
class Old(BaseModel):
    x: int


with warnings.catch_warnings():
    warnings.simplefilter("ignore")

    class Child(Old):
        pass

    class ChildOptOut(Old):
        model_config = ConfigDict(json_schema_extra={"deprecated": False})


for m in (Old, Child, ChildOptOut):
    print(m.__name__, m.model_json_schema().get("deprecated"))
```

Output:

```
Old True
Child True
ChildOptOut True
```

Expected: `Old True`, `Child None`, `ChildOptOut False`.

For runtime: defining `Child` emits one `DeprecationWarning`, while `Child(x=1)` and `Child.model_validate({"x": 1})` emit none. `Old(x=1)` emits one.

## Python, Pydantic & OS Version

```
             pydantic version: 2.14.3
        pydantic-core version: 2.50.4
          pydantic-core build: profile=release pgo=false
               python version: 3.15.2 (main, Nov 11 2026, 00:12:23) [Clang 23.1.3 ]
                     platform: macOS-27.2.1-arm64-arm-64bit-Mach-O
             related packages: typing_extensions-4.16.0
                       commit: unknown
```

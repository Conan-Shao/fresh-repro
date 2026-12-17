# `ValueError: zip() argument 2 is shorter than argument 1` for a generic type alias with type parameter defaults used with fewer arguments (regression in 2.14)

### Initial Checks

- [x] I confirm that I'm using Pydantic V2

### Description

Since 2.14.0, a generic type alias (PEP 695 `type` statement or `typing_extensions.TypeAliasType`) whose trailing type parameter has a default (PEP 696) can no longer be subscripted with fewer arguments than it has type parameters. Schema generation fails with a bare `ValueError` raised by `zip()`. In 2.13.5 the same code works and the missing argument falls back to its default.

```
Traceback (most recent call last):
  ...
  File ".../pydantic/_internal/_generate_schema.py", line 1464, in _type_alias_type_schema
    typevars_map = get_standard_typevars_map(obj)
  File ".../pydantic/_internal/_generics.py", line 239, in get_standard_typevars_map
    return dict(zip(parameters, args, strict=True))
ValueError: zip() argument 2 is shorter than argument 1
```

At runtime `Pair[str].__args__` is `(str,)`, while `Pair.__type_params__` has two parameters, so the strict `zip()` raises. `strict=True` was added to `get_standard_typevars_map()` in #13070 (Drop support for Python 3.9), together with the other `zip()` calls in the code base, so this looks like an unintended side effect rather than a deliberate change.

On 2.14.3, the related cases still work:
- a generic `BaseModel` with a type parameter default (`class Model[A, B = int](BaseModel)` used as `Model[str]`),
- the bare alias without subscription (`TypeAdapter(Pair)`), which uses the default,
- the fully parameterized alias (`Pair[str, int]`).

Expected: missing trailing arguments are filled from the type parameters' `__default__`, as they are for generic models. If partially parameterized aliases are not meant to be supported, a `PydanticSchemaGenerationError` would be clearer than a bare `ValueError` from `zip()`.

### Example Code

```Python
from pydantic import BaseModel, TypeAdapter

type Pair[A, B = int] = tuple[A, B]

print(TypeAdapter(Pair[str, int]).validate_python(('a', 1)))  # works

print(TypeAdapter(Pair[str]).validate_python(('a', 1)))
# 2.13.5: ('a', 1)
# 2.14.3: ValueError: zip() argument 2 is shorter than argument 1


class Model(BaseModel):
    value: Pair[str]  # same error at class creation


# typing_extensions.TypeAliasType with TypeVar defaults fails the same way:
import typing_extensions

A = typing_extensions.TypeVar('A')
B = typing_extensions.TypeVar('B', default=int)
TEPair = typing_extensions.TypeAliasType('TEPair', tuple[A, B], type_params=(A, B))
TypeAdapter(TEPair[str])  # 2.14.3: same ValueError
```

### Python, Pydantic & OS Version

```Text
pydantic version: 2.14.3
        pydantic-core version: 2.50.4
          pydantic-core build: profile=release pgo=false
               python version: 3.14.0 (v3.14.0:ebf955df7a8, Oct  7 2025, 08:20:14) [Clang 16.0.0 (clang-1600.0.26.6)]
                     platform: macOS-27.2.1-arm64-arm-64bit-Mach-O
             related packages: typing_extensions-4.16.0
                       commit: unknown
```

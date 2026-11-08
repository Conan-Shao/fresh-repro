# model_rebuild() fails with NameError: name 'T' is not defined on PEP 695 generic models with forward references`

### Selected Checklist
- [x] I have searched the existing issues and this is a new bug report.
- [x] I have provided a minimal reproducible example.

### Summary
When a generic `BaseModel` using Python 3.12+ PEP 695 syntax (`class Model[T](BaseModel): ...`) contains forward references referencing its own type parameters (e.g. in mutually recursive structures like `parent: 'Parent[T] | None'`), evaluation of the annotation is deferred. Calling `model_rebuild()` fails with:
`NameError: name 'T' is not defined` / `PydanticUndefinedAnnotation: name 'T' is not defined`.

This occurs because `rebuild_model_fields()` calls `_recreate_field_info()`, which calls `_typing_extra.eval_type()` without passing `type_params=cls.__type_params__`. Under PEP 695, type parameters exist only in `cls.__type_params__` and are not in the module's global or local namespaces. Without passing `type_params`, `typing._eval_type` cannot resolve `'T'`.

### Minimal Reproducible Example
```python
from pydantic import BaseModel

class Node[T](BaseModel):
    val: T
    parent: 'Parent[T] | None' = None

class Parent[T](BaseModel):
    child: 'Node[T]'

# Calling model_rebuild on the mutually recursive generic models:
Parent.model_rebuild()
```

### Observed Output
```text
Traceback (most recent call last):
  ...
  File "pydantic/_internal/_fields.py", line 657, in _recreate_field_info
    ann = _typing_extra.eval_type(
        field_info._original_annotation,
        *ns_resolver.types_namespace,
    )
  File "pydantic/_internal/_typing_extra.py", line 366, in eval_type
    return _eval_type(value, globalns, localns, type_params)
  File "pydantic/_internal/_typing_extra.py", line 432, in _eval_type
    evaluated = typing._eval_type(
        value,
        globalns,
        localns,
        type_params=type_params,
    )
  File "<string>", line 1, in <module>
NameError: name 'T' is not defined

The above exception was the direct cause of the following exception:

Traceback (most recent call last):
  ...
pydantic.errors.PydanticUndefinedAnnotation: name 'T' is not defined

For further information visit https://errors.pydantic.dev/2.15/u/undefined-annotation
```

### Expected Behavior
`Parent.model_rebuild()` and `Node.model_rebuild()` should succeed, allowing instances of `Parent[int]` and `Node[int]` to be constructed and validated with full type safety.

### Root Cause Analysis
1. In `pydantic/_internal/_fields.py`, `rebuild_model_fields()` delegates to `_recreate_field_info()`:
   ```python
   def rebuild_model_fields(cls: type[BaseModel], ...):
       ...
       new_field = _recreate_field_info(
           field_info, ns_resolver=ns_resolver, typevars_map=typevars_map, lenient=False
       )
   ```
2. In `_recreate_field_info()`:
   ```python
   ann = _typing_extra.eval_type(
       field_info._original_annotation,
       *ns_resolver.types_namespace,
   )
   ```
   `_recreate_field_info` does not accept or pass `type_params`.
3. In `pydantic/_internal/_typing_extra.py`, `try_eval_type()` also does not accept `type_params`:
   ```python
   def try_eval_type(
       value: Any,
       globalns: GlobalsNamespace | None = None,
       localns: MappingNamespace | None = None,
   ) -> tuple[Any, bool]:
       try:
           return eval_type(value, globalns, localns), True
   ```
4. While `_typing_extra.eval_type(value, globalns, localns, type_params=None)` supports `type_params`, it is never passed from `cls.__type_params__`. Under Python 3.12+ PEP 695, forward reference strings like `'Parent[T] | None'` evaluated in class scope require `type_params` to know what `'T'` refers to.

### Proposed Fix
Update `try_eval_type`, `_recreate_field_info`, and `rebuild_model_fields` to accept and pass `type_params`:
```diff
--- a/pydantic/_internal/_typing_extra.py
+++ b/pydantic/_internal/_typing_extra.py
@@ -334,12 +334,13 @@ def try_eval_type(
     value: Any,
     globalns: GlobalsNamespace | None = None,
     localns: MappingNamespace | None = None,
+    type_params: tuple[Any, ...] | None = None,
 ) -> tuple[Any, bool]:
     try:
-        return eval_type(value, globalns, localns), True
+        return eval_type(value, globalns, localns, type_params=type_params), True
     except NameError:
         return _type_convert(value), False

--- a/pydantic/_internal/_fields.py
+++ b/pydantic/_internal/_fields.py
@@ -604,6 +604,7 @@ def rebuild_model_fields(
     """
     rebuilt_fields: dict[str, FieldInfo] = {}
+    type_params = getattr(cls, '__type_params__', ())
     with ns_resolver.push(cls):
         for f_name, field_info in cls.__pydantic_fields__.items():
             if field_info._complete:
@@ -611,7 +612,7 @@ def rebuild_model_fields(
             else:
                 new_field = _recreate_field_info(
-                    field_info, ns_resolver=ns_resolver, typevars_map=typevars_map, lenient=False
+                    field_info, ns_resolver=ns_resolver, typevars_map=typevars_map, lenient=False, type_params=type_params
                 )
                 update_field_from_config(config_wrapper, f_name, new_field)
                 rebuilt_fields[f_name] = new_field
@@ -642,6 +643,7 @@ def _recreate_field_info(
     ns_resolver: NsResolver,
     typevars_map: Mapping[TypeVar, Any] | None,
     lenient: bool,
+    type_params: tuple[Any, ...] | None = None,
 ) -> FieldInfo:
     FieldInfo_ = import_cached_field_info()
 
@@ -649,17 +651,19 @@ def _recreate_field_info(
     if lenient:
         ann = _generics.replace_types(field_info._original_annotation, typevars_map)
         ann, evaluated = _typing_extra.try_eval_type(
             ann,
             *ns_resolver.types_namespace,
+            type_params=type_params,
         )
     else:
         ann = _typing_extra.eval_type(
             field_info._original_annotation,
             *ns_resolver.types_namespace,
+            type_params=type_params,
         )
         ann = _generics.replace_types(ann, typevars_map)
         ann = _typing_extra.eval_type(
             ann,
             *ns_resolver.types_namespace,
+            type_params=type_params,
         )
```

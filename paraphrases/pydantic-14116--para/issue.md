# Object graph structure is altered when deep-copying a model that references itself

### Initial Checks

- [x] I have verified that Pydantic V2 is being used.

### Description

Performing a deep copy on a Pydantic model containing a self-reference alters its object graph: instead of referencing the newly returned duplicate, the duplicated attribute references yet another duplicated model instance. This behavior occurs with both `copy.deepcopy(model)` and `model.model_copy(deep=True)`. As a result, logic that traverses the graph or relies on object identity to detect cycles may encounter an altered graph structure following the copy operation.

In the reproduction below, a standard Python dataclass maintains its self-referential structure. Pydantic ought to maintain this same linkage as well, while still producing a separate duplicate of the initial instance.

### Example Code

```python
from copy import deepcopy
from dataclasses import dataclass
from pydantic import BaseModel

@dataclass
class Plain:
    child: object = None

class Node(BaseModel):
    child: 'Node | None' = None

for cls in (Plain, Node):
    original = cls()
    original.child = original
    copied = deepcopy(original)
    print(cls.__name__, 'copy is original:', copied is original,
          'copy.child is copy:', copied.child is copied)

original = Node()
original.child = original
copied = original.model_copy(deep=True)
print('model_copy child is copy:', copied.child is copied)
```

Observed result:

```text
Plain copy is original: False copy.child is copy: True
Node copy is original: False copy.child is copy: False
model_copy child is copy: False
```

Expected behavior: each of the three self-reference checks should evaluate to `True`, while the resulting copies must still be separate instances from the originals.

In `BaseModel.__deepcopy__`, the new object is created and its fields are deep-copied without the original model first being mapped to the new object inside the memo dictionary. When an attribute references the original model, this missing mapping seems to trigger the creation of a second duplicate. Because `model_copy(deep=True)` invokes this method directly, both of these public entry points require test coverage. Note that this issue is about preserving graph identity, unlike the V1 set/hash exception reported in #3779.

### Python, Pydantic & OS Version

```text
             pydantic version: 2.14.1
        pydantic-core version: 2.50.1
          pydantic-core build: profile=release pgo=false
               python version: 3.11.0 (v3.11.0:deaf509e8f, Oct 24 2022, 14:43:23) [Clang 13.0.0 (clang-1300.0.29.30)]
                     platform: macOS-15.0-arm64-arm-64bit
             related packages: typing_extensions-4.16.0
```

This was additionally reproduced on a checkout of the current `main` branch (`4c65dbda9970a488e2ff21c8693fc6f6d70a3358`, 2.15.0a0+dev). Investigation and write-up were aided by Codex, and the reproduction script was run on both versions.

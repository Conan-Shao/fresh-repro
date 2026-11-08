# Client call_tool().data returns plain dicts for list[Model] results whose schema uses $defs

When a tool returns something that is not an object (a list of models, or `Model | None`), the server wraps the result as `{"result": ...}` and keeps the schema's `$defs` at the root of the output schema. `Client.call_tool(...).data` is then left as plain dicts with unparsed strings instead of typed objects with `date`/`datetime` values. A single `Model` return hydrates correctly, and no error or warning is logged. With default settings this hits any tool returning a list of a recursive model (trees, comment threads, folders); with `dereference_schemas=False`, or when a schema is over the inline limit, it hits `list[Model]` and `Model | None` as well.

Reproduction:

```python
import asyncio
from datetime import date

from pydantic import BaseModel

from fastmcp import Client, FastMCP


class TreeNode(BaseModel):
    value: int
    day: date
    children: list["TreeNode"] = []


mcp = FastMCP("demo")


@mcp.tool
def tree() -> TreeNode:
    return TreeNode(value=1, day=date(2024, 1, 2), children=[])


@mcp.tool
def trees() -> list[TreeNode]:
    return [TreeNode(value=1, day=date(2024, 1, 2), children=[])]


async def main() -> None:
    async with Client(mcp) as client:
        print("tree :", (await client.call_tool("tree")).data)
        print("trees:", (await client.call_tool("trees")).data)


asyncio.run(main())
```

Run it with `python repro.py`.

Actual output:

```
tree : Root(value=1, day=datetime.date(2024, 1, 2), children=[])
trees: [{'value': 1, 'day': '2024-01-02', 'children': []}]
```

Expected: `trees` hydrates to a list of typed objects with a `datetime.date` for `day`, the same way `tree` does.

The client narrows the output schema to `properties.result` before building the type, which seems to drop the `$defs` that the inner `$ref`s point at.

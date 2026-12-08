# prompts/get returns internal error -32603 rather than -32602 when a required argument is omitted

When `prompts/get` is invoked for a prompt and a required argument is omitted, it yields the JSON-RPC error -32603 (internal error). According to the error-handling section for prompts in the MCP specification, "Missing required arguments" corresponds to -32602 (invalid params), and invoking a tool while omitting a required argument already produces a validation error. Furthermore, when `mask_error_details=True` is set, the error message is removed, preventing an agent or client from identifying the omitted argument.

In `FunctionPrompt.render`, the plain `ValueError("Missing required arguments: ...")` gets intercepted by the broad `except Exception` block inside `FastMCP.render_prompt`, wrapping the exception in a `PromptError` which subsequently translates to -32603.

```python
import asyncio

from fastmcp import Client, FastMCP
from fastmcp.exceptions import MCPError


async def main() -> None:
    for mask in (False, True):
        mcp = FastMCP("demo", mask_error_details=mask)

        @mcp.prompt
        def summarize(topic: str) -> str:
            return f"Summarize {topic}"

        async with Client(mcp) as client:
            try:
                await client.get_prompt("summarize", {})
            except MCPError as e:
                print(f"mask={mask} code={e.error.code} message={e.error.message!r}")


asyncio.run(main())
```

Execute using `uv run python repro.py`.

Observed result:

```
mask=False code=-32603 message="Error rendering prompt 'summarize': Missing required arguments: {'topic'}"
mask=True code=-32603 message="Error rendering prompt 'summarize'"
```

Expected behavior: irrespective of `mask_error_details`, both executions should return the -32602 code along with a message that identifies `topic` as the missing argument.

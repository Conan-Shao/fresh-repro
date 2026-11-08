# Resource template with a literal `?` is listed but can never be read

### What happened?

A resource template that writes its query as literal text, such as `search://items?q={q}`, registers without error and is returned by `resources/templates/list`, but every read of it answers `Resource not found`.

The same happens through `mount()` and `create_proxy()`. The proxy case is the painful one: a backend built with the official SDK's `MCPServer` serves this template fine when read directly, but behind a FastMCP proxy the template is listed and the read never reaches the backend.

Expected: the read returns `q=abc`. The template is plain RFC 6570 simple expansion after literal text.

I have a small fix with tests and would like to send it as a linked PR.

### Example Code

```Python
import asyncio

from fastmcp import Client, FastMCP

mcp = FastMCP("demo")


@mcp.resource("search://items?q={q}")
def search(q: str) -> str:
    return f"q={q}"


async def demo():
    async with Client(mcp) as client:
        templates = await client.list_resource_templates()
        print([t.uriTemplate for t in templates])  # ['search://items?q={q}']
        # MCPError: Resource not found: 'search://items?q=abc'
        print(await client.read_resource("search://items?q=abc"))


if __name__ == "__main__":
    asyncio.run(demo())
```

### Version Information

```Text
FastMCP version:                                        4.1.1.dev2+e2fcc412
MCP version:                                                          2.0.0
Python version:                                                      3.12.3
Platform:                                        macOS-27.0-arm64-arm-64bit
FastMCP root path: ~/Projects/oss-bug-hunt/fastmcp/fastmcp_slim
```

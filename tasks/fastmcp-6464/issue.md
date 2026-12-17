# OpenAPI tool drops the HTTP client’s session cookie when a declared cookie is supplied

### What happened?

An OpenAPI tool drops the HTTP client’s session cookie when the caller supplies an unrelated, declared cookie parameter. Omitting the parameter sends `session=abc`. Passing `lang=en` sends only `lang=en`, so an API that requires the session cookie loses authentication. I expected both cookies, as with `httpx2.AsyncClient.build_request(..., cookies={"lang": "en"})`.

### Example code

```python
import asyncio
import httpx2
from fastmcp import Client, FastMCP

async def main():
    def echo(request):
        print(request.headers.get("cookie"))
        return httpx2.Response(200, json={"ok": True})

    spec = {
        "openapi": "3.1.0", "info": {"title": "demo", "version": "1"},
        "paths": {"/items": {"get": {
            "operationId": "items",
            "parameters": [{"name": "lang", "in": "cookie", "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok"}},
        }}},
    }
    async with httpx2.AsyncClient(base_url="https://example.test", cookies={"session": "abc"},
                                  transport=httpx2.MockTransport(echo)) as http:
        async with Client(FastMCP.from_openapi(openapi_spec=spec, client=http)) as mcp:
            await mcp.call_tool("items", {})
            await mcp.call_tool("items", {"lang": "en"})

asyncio.run(main())
```

### Version information

FastMCP 4.1.8 and main (`7130424`), MCP 2.3.0, httpx2 2.16.0, Python 3.12.13, macOS arm64. Verified with synthetic cookies and a local mock transport.

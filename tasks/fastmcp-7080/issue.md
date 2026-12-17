# fastmcp discover aborts when a Cursor config is not valid UTF-8

### What happened?

Running `fastmcp discover` with a Windows-1252 `.cursor/mcp.json` raises `UnicodeDecodeError` and hides the servers from a valid project `mcp.json`. I expected discovery to warn about the Cursor file and still list the project server.

### Example Code

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastmcp.cli.discovery import discover_servers

with TemporaryDirectory() as directory:
    root = Path(directory)
    (root / ".cursor").mkdir()
    (root / ".cursor" / "mcp.json").write_text(
        '{"mcpServers": {"café": {"command": "python"}}}', encoding="cp1252"
    )
    (root / "mcp.json").write_text(
        '{"mcpServers": {"demo": {"command": "python"}}}', encoding="utf-8"
    )
    with patch.object(Path, "home", return_value=root):
        print([server.name for server in discover_servers(root)])
```

### Version Information

FastMCP `main` at `8202f045c`, MCP 2.3.0, Python 3.12.16, Windows.

Prepared with Codex assistance.

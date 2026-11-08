# fastmcp：uv 工作区（fastmcp、fastmcp-slim、fastmcp-remote、fastmcp-tasks），按 uv.lock 装默认的 dev 组，
# 和 CI（run-tests.yml）一样。快照里没有 git 标签，版本号用 pyproject 里的 fallback-version（0.0.0）。
# import: fastmcp
UV_PROJECT_ENVIRONMENT="$VIRTUAL_ENV" uv sync --frozen --python "$VIRTUAL_ENV/bin/python"

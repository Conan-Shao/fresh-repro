# isort：按 uv.lock 装 dev 组和全部 extras，和 CI（continuous-integration.yml）一样。
# import: isort
UV_PROJECT_ENVIRONMENT="$VIRTUAL_ENV" uv sync --frozen --all-extras --python "$VIRTUAL_ENV/bin/python"

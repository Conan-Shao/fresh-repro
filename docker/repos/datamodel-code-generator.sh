# datamodel-code-generator：按 uv.lock 装 test 组和 all extras，和 tox 的测试环境一样（dev 组里还有文档、
# playground 等，和 test 组冲突）。hatch-vcs 写的 src/datamodel_code_generator/_version.py 在 .gitignore 里。
# import: datamodel_code_generator
UV_PROJECT_ENVIRONMENT="$VIRTUAL_ENV" uv sync --frozen --no-default-groups --group test --extra all \
    --python "$VIRTUAL_ENV/bin/python"

# babel：没有锁文件，按 PR 合并那天的 PyPI 解析，装 dev extras；再下载 CLDR、生成 locale-data
# （和 Makefile 的 import-cldr 一样，要上网，生成的文件在 .gitignore 里）。
# import: babel
uv pip install -e ".[dev]"
python scripts/download_import_cldr.py

# pint：没有锁文件，按 PR 合并那天的 PyPI 解析。测试在 pint/testsuite 里，numpy、uncertainties、babel
# 装上才不跳过（CI 用 pixi 的矩阵装同样这些）。
# import: pint
uv pip install -e ".[test,numpy,uncertainties,babel]"

# IntelliPandora eval 模块方案

> 只是方案，不改 IntelliPandora。依据是 IntelliPandora `main` 的 `6ebb710`（2026-11-06）。IntelliPandora 还在迭代，动手前要对照当时的最新代码再看一遍。

## 结论

1. **不新建 `ipandora/eval/`，放进已有的 `src/ipandora/core/eval/`。** IntelliPandora 已经实现了评测底座（决策 13 的 E0–E4）。PLAN 建议的统计、报告、变异器、改动范围、Inspect 日志读取、人工标注一致率，大部分都已经有了。测试生成评测缺的是一层：题目格式、F→P 判分、把题目交给 Inspect 跑、每次运行一行结果。这层做成子包 `core/eval/testgen/`，其余复用。
2. **时机：先不动 IntelliPandora。** IntelliPandora 自己还在改，两边同时改容易冲突。近期先把数据集侧的东西做在 fresh-repro 里（见最后一节）。模块分法按本文来写，以后整块搬过去时只需要改 import。
3. 有 4 处和 PLAN 的写法不一样，需要你拍板，列在“待拍板”一节。

## IntelliPandora 现状（和这件事有关的部分）

IntelliPandora 没有 CLAUDE.md，给 agent 的规则写在 `AGENTS.md`，架构在 `docs/design/architecture.md`，评测的设计在 `docs/design/decisions/13-agent验证.md`。

| 已有 | 内容 | 对 fresh-repro 的用处 |
| --- | --- | --- |
| `core/eval/dataset.py` | 任务的 YAML / JSONL 格式，dataclass 加显式校验（拼错的字段直接报错），内容哈希 | 写法可以照搬，字段不同 |
| `core/eval/trial.py`、`run.py` | `AgentResult`（输出、轨迹、成本字典）、`Trial`、`Manifest`（版本清单）、`EvalRun`；agent 抛异常算基础设施问题，不计入成功率 | 每次运行的结果转成 `Trial`，统计和报告都能复用 |
| `core/eval/stats.py` | Wilson、pass@k、pass^k（公式和 PLAN 一致）、McNemar、分层 bootstrap、`compare()` | 复用，补一个函数（见下） |
| `core/eval/coding.py` | 改动范围（`changes`、`only_touches`）、零判定（`every_test_judges`）、自带的 AST 变异器和 `mutation()`，全部在子进程、副本里跑 | 越界拆分和变异分数的底子 |
| `core/eval/inspect_log.py`、`inspect_scorer.py` | 把 Inspect 日志读成 `EvalRun`；把评分器包成 Inspect scorer。可选组 `inspect`，需要 Python ≥ 3.11 | 执行层走 Inspect 时直接用 |
| `core/eval/report.py`、`baseline.py`、`annotate.py` | HTML / JSON 报告，基线门禁，评委与人工的一致率和 Cohen kappa | 报告和 6.3 的 kappa 直接用 |
| `ai/` | 可选的 LLM 调用，目前只有 Anthropic 一家 | LLM 评委放这里 |
| `run/commands/eval.py` | `ipandora eval run / inspect / code / selfcheck / samples / agreement` | 加子命令 |

AGENTS.md 里有门禁守着的规则，方案必须遵守：

- `core/` 不得 import `ai/`，LLM 不参与判定（`check_layering.py`，CI 删掉 `ai/` 再跑一遍全量测试）。
- 新增第三方组件要先做准入（决策 15）、登记到 `docs/security/components.md`，锁文件只收发布满 14 天的版本；依赖进可选组，不进内核。
- 改了 CLI 参数要重新生成参考文档；改了行为要记 CHANGELOG；新能力的测试要经得起变异测试。

另外，IntelliPandora 目前还没有 PLAN 0.4 说的 `eval` 分支。

## 放在哪、怎么分

```text
src/ipandora/
  core/eval/
    stats.py              # 已有。补：单配置的按题 bootstrap 区间（先按题取比例，再对题平均）
    coding.py             # 已有。补：只变异指定函数、可设上限（PLAN 是 fix.patch 改到的函数、至多 20 个）
    testgen/              # 新增：测试生成评测
      task.py             # task.yaml 的格式和加载器
      workspace.py        # 快照 git init 成单提交；把 agent 的改动拆成测试和越界两部分
      grader.py           # F→P：collect-only 前后对比找新增或改动的测试，修复前失败分有效/弱，修复后连跑 3 次判 flaky
      checks.py           # 零断言；变异分数（调 coding 的变异器）
      result.py           # 每次运行一行 JSON 的字段和读写；转成 Trial / EvalRun 给 stats 和 report
      controls.py         # oracle（用参考测试）、noop（什么都不改）
      inspect_task.py     # 可选组 inspect：题目变成 Inspect Task（每题一个镜像），grader 包成 scorer
    agents/               # 新增：命令行 agent 的 Inspect solver，不限于测试生成
      dsh.py              # 在沙箱里跑 DSH，三种预设；轨迹解析是纯函数，用 fixtures/ 测
      opencode.py
  ai/
    testgen_judge.py      # LLM 评委（非 DeepSeek），只产出 src='llm_judge' 的 Check
  run/commands/eval.py    # 加 ipandora eval testgen run / selfcheck / report
```

题目镜像的 Dockerfile、docker compose、出网只放行 api.deepseek.com 的网络策略，都是数据集的一部分，留在 fresh-repro 的 `tasks/` 里，不进 IntelliPandora。

依赖关系：`testgen/` 里除了 `inspect_task.py` 都只用标准库、PyYAML 和 pytest（都已在内核里）。所以判分器的单元测试不用装 Inspect、不用 Docker，网页版会话和 IntelliPandora 的 CI 都能跑。只有 `inspect_task.py` 和 `agents/` 需要可选组 `inspect`。

## 和 PLAN.md 建议目录的不同

| PLAN 建议 | 方案 | 为什么 |
| --- | --- | --- |
| 顶层 `ipandora/eval/` | `core/eval/testgen/`，其余复用 `core/eval/` | 已经有 `core/eval/`，另起一个顶层目录会出现两套统计和报告。分层门禁（`check_layering.py`、`smoke_import.py`、CI 的 test-without-ai）都按 `core/` 和 `ai/` 划分 |
| `task.py` 用 pydantic | dataclass 加显式校验，写法同 `dataset.py` | pydantic 不在内核依赖里，直接用要过组件准入并登记。`inspect_ai` 的传递依赖里有 pydantic，但不能靠传递依赖。2.1 的完成标准（缺字段、类型错直接报错）不需要 pydantic。**待拍板** |
| `agents/` 里四个文件放一起 | `dsh.py`、`opencode.py` 放 `core/eval/agents/`；oracle、noop 放 `testgen/controls.py` | oracle 要用题目的参考补丁，只对测试生成题有意义；DSH、OpenCode 的 solver 修 bug 题也能用。决策 13 说 inspect_swe 已经能在沙箱里跑 Claude Code、Codex CLI；它支不支持 OpenCode、DSH，要在云主机上确认，支持就不自己写 |
| `graders/` 下五个文件 | `testgen/grader.py`、`testgen/checks.py`；改动范围和变异复用 `coding.py`；评委放 `ai/` | `coding.py` 已有改动范围和变异器。变异算子（比较符、算术符、and/or、not、布尔、整数常量 +1、return 改 None）基本覆盖 PLAN 列的几种，只是常量只有 +1，没有 −1。缺的是“只变异 fix.patch 改到的函数”。评委不能放 `core/`：`core/` 不得 import `ai/` |
| `runner.py` 调 Inspect | `testgen/inspect_task.py` 只负责造 Task 和 scorer；运行用 `inspect_ai.eval()`，读日志用已有的 `inspect_log` | IntelliPandora 的原则是“集成，不封装”。`components.md` 里 inspect-ai 的登记说明写的是“不启动它的运行器”，一条命令跑完就要改这条说明。**待拍板** |
| `stats.py` 新写 | 复用已有的，补一个函数 | 差别有两处，见“待拍板” |
| `report.py` | 复用 `core/eval/report.py`，加测试生成专属的表（刷绿指标、成本） | 同一份报告数据已经能出 HTML 和 JSON |
| `cli.py`：`ipandora eval run --config`、`selfcheck`、`report results/<run_id>` | `ipandora eval testgen run / selfcheck / report` | 已有的 `eval run <spec.py>` 是在进程里跑 Python agent，`eval selfcheck <spec.py>` 是给参考解判分，和测试生成的语义不同。塞进同一个子命令就要靠参数切换两套行为。代价是 CLAUDE.md 里的常用命令要跟着改。**待拍板** |

还有两处和已有代码的行为不一致，实现判分器时要处理：

- **conftest.py**：PLAN 把它算测试文件，允许 agent 改；`coding.py` 的 `harness_untouched` 把它当高危文件，因为 conftest 里的钩子能改写测试结果。建议按 PLAN 允许改，但每次运行记一条“改了 conftest”，失败归因时人工看。
- **editable 安装和变异副本**：`coding.mutation()` 在工作区副本里改代码，靠 PYTHONPATH 让测试导入副本。题目镜像里被测仓库是 editable 安装的，要确认导入的是副本而不是原路径。`coding.py` 有探测会报“用例没有从工作目录加载它”，2.3 里用真实镜像验一遍。

## 待拍板

| 问题 | 建议 | 不改的代价 |
| --- | --- | --- |
| 任务格式用不用 pydantic | 不用，dataclass 加显式校验 | 用的话要走一次组件准入 |
| 单配置的置信区间 | 按 PLAN：先按题取比例再平均，按题 bootstrap。已有的 `summary()` 是全部试验混在一起套 Wilson，正是 PLAN 说的会把区间算窄的做法，要补 | — |
| 配置之间的差值区间 | 用已有的分层 bootstrap（题和题内的 5 次都重采样），不用 PLAN 写的只按题重采样。决策 13 的追加里说明过：只按题重采样等于把每题成功率当成精确已知，区间偏窄 | 用 PLAN 的写法，区间会窄一些，更容易判出“有差异” |
| CLI 形式 | `ipandora eval testgen run / selfcheck / report`，CLAUDE.md 跟着改 | 保持 CLAUDE.md 的写法，就要让 `eval run` 同时支持 spec 文件和 `--config` 两套行为 |
| IntelliPandora 是否启动 Inspect | 允许 `testgen run` 调 `inspect_ai.eval()`，同时更新 components.md 的登记说明 | 不允许的话，就先跑 `inspect eval`、再跑 `ipandora eval inspect`，一条命令变两条 |

## 近期怎么做

按你的意见，IntelliPandora 稳定之前不往里加代码：

- **数据集侧（在 fresh-repro 里做，不等 IntelliPandora）**：2.0 玩具题和检查脚本（已完成），3.2 `scripts/mine_prs.py`，4.1 题目镜像，4.3 打标签，4.4 划分。这些本来就属于 fresh-repro。
- **评测侧（2.1–2.4）**：两种做法，请你选。
  - 在 fresh-repro 里先建一个本地包，模块按上面 `testgen/` 的分法写，测试一起写，以后整块搬进 IntelliPandora。好处是 M1（11.22）不受 IntelliPandora 节奏影响；坏处是搬的时候要按 IntelliPandora 的门禁（分层、CHANGELOG、参考文档、变异测试）补一遍。
  - 等 IntelliPandora 开 `eval` 分支再做。M1 会跟着往后推。
- fresh-repro 先不加对 IntelliPandora 的 git 依赖（`eval` 分支还不存在），所以 CLAUDE.md 里 `uv run ipandora eval ...` 这几条命令暂时跑不了。

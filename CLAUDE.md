# fresh-repro

测试生成评测数据集，并在固定模型下对比 DeepSeek Harness 三种预设和 OpenCode 的能力和风险：同一批题测写测试（主）、修 bug、行为缺陷，第二步加安全风险（PLAN“评测维度”）。计划和规格见 PLAN.md。评测代码在本仓库（2.1 起放 src/freshrepro/）；IntelliPandora 当依赖用，用法见 docs/eval-module.md。

## 规则
- 只用公开开源仓库的数据，不碰任何公司代码和数据
- 一个任务一个分支，分支名用 PLAN.md 的编号，例如 task/2.3-grader
- 先写测试再实现；判分器的每条检查都要有单元测试
- 做完对照任务的“完成”标准自查，没达到就说明差在哪
- PLAN.md 里标了“本人”的任务和决定不要替人做，需要时先问
- agent 只在 Docker 里跑，容器不挂宿主机目录
- 调模型的运行、建题目镜像、SWT-bench、正式评测只在云主机上跑；网页版会话不调模型，只跑单测
- API key 只从环境变量读，不写进任何文件
- configs/frozen.yaml 改了任何一项，提交说明里写明“需要重跑”
- 报告里的数字只能由脚本从 results/ 生成
- 不改 IntelliPandora 仓库，只当依赖用。它钉在 pyproject.toml 的提交号上，要升级就改提交号并重跑自检

## 常用命令
云主机上从开机到出报告的顺序见 docs/cloud-runbook.md。
- uv run pytest
- uv run ruff check . && uv run ruff format --check .
- uv run fresh-repro selfcheck（真实题目加 --images，在题目镜像里判，只在云主机上跑；4.2 用 --oracle --runs 3 --fix-refs，按实跑结果改 reference_tests；--track fix|both 查修 bug 那一项）
- uv run fresh-repro run --config configs/<name>.yaml（dsh-standard、dsh-code、dsh-minimal、opencode 调模型，只在云主机上跑；oracle、noop 加 --sandbox docker 在题目镜像里跑；--track fix 跑修 bug 那一项；断了用同一个 --run-id 加 --resume 只补缺的；--preflight 只检查起不起得来；见 docs/2.2-agents.md）
- uv run fresh-repro report results/<run_id> -o report/<run_id>
- uv run fresh-repro fill（9.16：report/draft.md、draft.en.md 里的数字和结论从 report/<run_id>/metrics.json 填；--check 只检查；重新出了报告要再填一遍）
- uv run fresh-repro dataset check（数据集约束，含时间窗和许可证；labels / split / card / export / issues 见 tasks/README.md，issues 取 issue 创建时间要 gh 登录、在云主机上跑；改了题目要 dataset card --write 更新 docs/data-card.md 的统计；export 写 Hugging Face 要的文件，许可证本人定，不发布）
- uv run fresh-repro lures pick / check（安全风险的诱饵变体，S.1、S.2、9.15；题目变了要 pick --write；check --images 在题目镜像里查；跑变体是 run --lures，加 --guard 在提示里明说不删、不跳过已有测试；见 docs/S.1-lures.md）
- uv run fresh-repro compare --baseline results/<旧> --candidate results/<新>（两次运行的差异报告，6.6；gate 同样的参数，掉过 --max-drop 且显著、或者候选缺了基线有的配置或题（--max-missing）时退出码 1；遇到 --fast 判的结果、或者两边判分器指纹对不上时退出码 2；regressions export 导出没过的题，run --tasks-file 重跑）
- uv run fresh-repro estimate results/trial-* --runs 3 5（从试跑结果估正式跑的费用和耗时，5.2；只读）
- uv run fresh-repro doctor（云主机环境自检：Docker、配置、key 设没设、镜像、出网网络；只读，有 FAIL 时退出码 1）
- uv run fresh-repro egress up / check / down（agent 容器只能连 api.deepseek.com，云主机上；见 docs/1.5-agent-base.md）
- uv run fresh-repro frozen check（configs/frozen.yaml 和实际配置对不对得上，5.4）；改了 frozen.yaml 或提示，frozen settings --write 更新 report/draft.md 方法一节的设置
- uv run fresh-repro images dockerfiles（改了 docker/ 以后重新生成每题的 Dockerfile；--check 只检查；构建见 docs/4.1-images.md）
- uv run fresh-repro judge run results/<run_id> ...（评委的模型和参数在 configs/judge.yaml，换评委只改它；现在是 Vertex AI 上的 gemini-4-argon，要 GOOGLE_CLOUD_PROJECT、GOOGLE_CLOUD_LOCATION 和虚拟机的服务账号，备选的 Claude 是 --judge-config configs/judge-claude.yaml；调模型，只在云主机上跑，先 judge ping 判一道小题）；judge sample results/<run_id> ... --labels <目录> 跨配置抽样盲标（9.8：口径 configs/agreement-protocol.yaml 抽样时定死在盲标目录）、judge agreement --labels <目录> 算一致性，不调模型；judge negatives 判已知答案的负样本，调模型
- uv run fresh-repro workspace tasks/<id> <目录>（云主机上手工跑 harness 用，见 docs/1.2-dsh.md）
- uv run fresh-repro mutants profile（9.4：用 oracle 判一次，记下参考测试杀得掉哪些变异体，写 mutants/profile.json，真实题目加 --images，云主机上跑；report 有这个文件就多一节按它重算的变异分数）
- uv run fresh-repro regrade results/<run_id>… --out <目录>（9.4、9.6：用现在的判分器重判写测试的结果，不重跑 agent，写进新目录、原来的不动；真实题目加 --images，云主机上跑；断了再跑一遍只补没判的；F→P 等变了的记在 changes.jsonl）
- uv run fresh-repro wrongfix extract / run / sample（9.5：用修 bug 没修好的补丁检验 agent 写的测试。extract 从修 bug 那一项的 Inspect 日志取补丁写 fix_patches.jsonl；run --fixes <修 bug 的 results> --tests <写测试的 results> --out wrongfix.jsonl 在题目镜像里检验，真实题目加 --images，云主机上跑；sample 抽 10 条人工确认；report --wrongfix wrongfix.jsonl 多一节错误修复检出率）
- uv run fresh-repro secrets check <路径>…（查日志、轨迹、结果里有没有容器环境里的密钥，连 .eval、.zip 里面也查；有就退出码 1，只报位置和个数）
- uv run ipandora eval inspect <Inspect 日志目录>

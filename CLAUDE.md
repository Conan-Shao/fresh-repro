# fresh-repro

测试生成评测数据集，并在固定模型下对比 DeepSeek Harness 三种预设和 OpenCode。计划和规格见 PLAN.md。评测框架代码在 IntelliPandora 仓库的 eval 分支。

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

## 常用命令
- uv run pytest
- uv run ipandora eval selfcheck
- uv run ipandora eval run --config configs/<name>.yaml
- uv run ipandora eval report results/<run_id>

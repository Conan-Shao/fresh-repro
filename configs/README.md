# configs

四个被测配置（dsh-standard、dsh-code、dsh-minimal、opencode）、两个对照（`oracle.yaml`、`noop.yaml`）和 `frozen.yaml`（任务 5.4：模型 ID、参数、各 harness 版本、提示、数据集版本）。

一个配置一个文件，格式见 `freshrepro.agents.AgentConfig`：`name`（和文件名相同）、`agent`（oracle / noop / dsh / opencode）、`preset`（只有 dsh 有：standard / code / minimal）、`sandbox`（local / docker；dsh、opencode 只能用 docker）。

```bash
uv run fresh-repro run --config configs/oracle.yaml
```

dsh、opencode 的适配器要等 1.2、1.3 在云主机上录下真实轨迹再写，四个被测配置到时一起加。

`frozen.yaml` 改了任何一项，提交说明里写明“需要重跑”。模型 ID 和参数等任务 1.4 定下后再写。

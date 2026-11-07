# fixtures

云主机上录下的真实轨迹样例（任务 1.2、1.3），给网页版写适配器的轨迹解析时当测试数据。

只放挑出来的小样例，这个目录不受 `.gitignore` 里轨迹规则的影响。完整轨迹压缩后传 Hugging Face。

## 布局

一次运行一个目录，`<harness>/<预设>-<题目>/`，例如 `dsh/standard-toy-pager/`、`opencode/default-toy-pager/`：

| 文件 | 内容 |
| --- | --- |
| `meta.yaml` | 见下 |
| `stdout.txt`、`stderr.txt` | harness 的标准输出和标准错误，原样 |
| `sessions/` | harness 自己的会话日志，原样拷出（DSH 是 `$DSH_HOME/sessions/`）。不要拷 `.credentials.yaml` |
| `patch.diff` | 工作区相对开始那个提交的改动，规则和评测一样（见 docs/1.2-dsh.md 第 6 步） |

`meta.yaml`：

```yaml
harness: dsh
version: 0.1.0-rc.8          # dsh --version 的原样输出
preset: standard              # PLAN 的叫法：standard / code / minimal
how: dsh --profile headless   # 怎么选的这个预设：完整命令，或 Python SDK 的参数
model: deepseek-v4-flash      # 实际用的模型 ID
task: toy-pager
date: 2026-11-08
exit_code: 0
seconds: 95
session_upload: off           # DSH 默认上传会话日志，已定一律关掉
how_upload_off: ""            # 怎么关的：配置文件和写法
notes: ""                     # 超时、出错、看到的异常
```

提交前检查里面没有 API key（`grep -rn "sk-" fixtures/`），单个目录不超过 1 MB。步骤见 [docs/1.2-dsh.md](../docs/1.2-dsh.md)。

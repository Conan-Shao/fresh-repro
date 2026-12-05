# syntax=docker/dockerfile:1.7
# agent 基础镜像（PLAN 1.5）：装好 DSH 和 OpenCode，版本写死，和 configs/frozen.yaml 一致
# （fresh-repro frozen check 会核对）。4.1 的题目镜像都 FROM 它。构建（要能上网）：
#   docker build -t fresh-repro/agent-base:v1 docker/agent-base
# 评测配置（configs/dsh、configs/opencode、scripts/dsh_sdk_run.py）不打进镜像，运行时放进容器：
# 改配置不用重建全部题目镜像。出网限制不在镜像里，见 freshrepro/egress.py 和 docs/1.5-agent-base.md。
#
# 基于 node:24-bookworm：DSH 要求 Node >= 24.9.0；它建在 buildpack-deps:bookworm 上，有 git、curl、
# C 编译器（node-pty 和题目镜像里少数依赖要现编）。第一次建好后按 docs/1.5-agent-base.md 把它钉到摘要上。
FROM node:24-bookworm@sha256:9a870218441ce75f25e49dff2ab2a8eefd47004b77da810b4b51986adf4cffcc

ARG DSH=@deepseek-ai/dsh@0.2.2-rc.1
ARG OPENCODE=opencode-ai@1.19.5
ARG DSH_SDK=deepseek-harness-sdk==0.2.1rc2
ARG RIPGREP=15.1.0
# 依赖按这一刻 npm、PyPI 上有的版本解析（npm --before、uv --exclude-newer），重建出来一样
ARG LOCK_DATE=2026-11-08T00:00:00Z

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /uvx /usr/local/bin/
ENV UV_PYTHON_INSTALL_DIR=/opt/python

# socat：出口转发容器用（freshrepro/egress.py），转发容器直接用这个镜像。
# python3-pytest：玩具题（纯 Python）直接在这个镜像里跑，1.2 录轨迹、1.5 验收用；题目镜像的 /opt/venv 在 PATH 前面
RUN apt-get update \
    && apt-get install -y --no-install-recommends socat python3-pytest \
    && rm -rf /var/lib/apt/lists/*

# ripgrep：OpenCode 在 PATH 里找不到 rg 就从 GitHub 下 15.1.0，运行时上不了 GitHub，先装好同一个版本
RUN <<'FRESH_REPRO_EOF'
#!/usr/bin/env bash
set -euxo pipefail
cd /tmp
name="ripgrep-${RIPGREP}-x86_64-unknown-linux-musl"
url="https://github.com/BurntSushi/ripgrep/releases/download/${RIPGREP}/${name}.tar.gz"
curl -fsSLO "$url"
curl -fsSLO "$url.sha256"
sha256sum -c "${name}.tar.gz.sha256"
tar xzf "${name}.tar.gz"
install -m 755 "${name}/rg" /usr/local/bin/rg
rm -rf "${name}" "${name}.tar.gz" "${name}.tar.gz.sha256"
FRESH_REPRO_EOF

# DSH 和 OpenCode
RUN npm install -g --before="${LOCK_DATE}" "${DSH}" "${OPENCODE}" && npm cache clean --force

# DSH 的 Python SDK：minimal 预设用它的客户端（scripts/dsh_sdk_run.py），dsh_bin 指向上面 npm 装的 dsh，
# 所以不装它自带的运行时（--no-deps，另装它要的 pydantic）
RUN uv venv -q --managed-python --python 3.12 /opt/dsh-sdk \
    && uv pip install -q --python /opt/dsh-sdk/bin/python --exclude-newer "${LOCK_DATE}" --no-deps "${DSH_SDK}" \
    && uv pip install -q --python /opt/dsh-sdk/bin/python --exclude-newer "${LOCK_DATE}" "pydantic>=2.12,<3" \
    && rm -rf /root/.cache/uv

# 自查：版本和上面写的一样；判分器、题目镜像、转发容器要用的命令都在。记下装了什么
RUN <<'FRESH_REPRO_EOF'
#!/usr/bin/env bash
set -euxo pipefail
test "$(dsh --version)" = "${DSH##*@}"
test "$(opencode --version)" = "${OPENCODE##*@}"
rg --version | head -1 | grep -q "^ripgrep ${RIPGREP}"
/opt/dsh-sdk/bin/python -c "import deepseek_harness"
command -v git curl bash timeout socat
python3 -m pytest --version
mkdir -p /opt/fresh-repro
{
    node --version
    echo "dsh $(dsh --version)"
    echo "opencode $(opencode --version)"
    rg --version | head -1
    uv pip freeze --python /opt/dsh-sdk/bin/python
} > /opt/fresh-repro/agent-base.txt
FRESH_REPRO_EOF

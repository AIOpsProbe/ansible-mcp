# ansible-mcp-server

将 Ansible 控制节点封装为 **Model Context Protocol (MCP)** 服务，让大模型和 AI 客户端能够通过标准 MCP 协议查询主机清单、测试连通性、执行 ad-hoc 命令以及运行 playbook。

服务基于官方 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 的 `FastMCP` 实现，使用 Streamable HTTP 传输（端点 `/mcp`），内置 Token 鉴权、只读模式、模块白名单、超时保护与敏感变量脱敏。

## 特性

- **标准 MCP 协议**：Streamable HTTP，端点 `/mcp`，兼容支持远程 MCP 的客户端
- **7 个工具**：版本查询、清单查询、连通性测试、ad-hoc 执行、playbook 保存/校验/执行
- **安全默认**：
  - Bearer Token / `X-API-Key` 鉴权（`ANSIBLE_MCP_TOKEN`）
  - 只读模式（`ANSIBLE_MCP_READ_ONLY=1`），一键禁用所有变更类工具
  - 模块白名单（`ANSIBLE_MCP_ALLOWED_MODULES`）
  - playbook 文件名与目录限制，拒绝路径穿越与符号链接逃逸
  - `list_inventory` 返回前对 password / token / secret 类变量脱敏
- **稳定性**：
  - 所有子进程调用都有超时，超时后终止整个进程组（连带清理 ssh 子进程）
  - 不经过 shell，参数以列表传递，不存在命令拼接注入
  - 统一注入 `ANSIBLE_HOST_KEY_CHECKING=False`、`ANSIBLE_NOCOLOR=1` 等环境变量
  - 输出长度截断，避免撑爆模型上下文
- **可观测**：每次工具调用记录结构化审计日志（工具名、参数、退出码、耗时）

## 运行要求

- Python 3.11+
- 运行环境 `PATH` 中可用的 Ansible 控制节点：`ansible`、`ansible-playbook`、`ansible-inventory`（`pip install ansible-core` 即可）
- 目标主机的 SSH 客户端与凭据（密码认证需安装 `sshpass`）

服务必须部署在 **Ansible 控制节点** 上（即安装了上述 CLI 的机器）；被管理主机只需能通过 SSH 访问，不需要安装任何组件。

## 快速开始

```bash
git clone https://github.com/AIOpsProbe/ansible-mcp.git ansible-mcp-server
cd ansible-mcp-server

# 创建虚拟环境（Ubuntu 24.04 / Debian 12 等受 PEP 668 保护的系统，直接 pip install 会报
# externally-managed-environment，务必使用 venv 里的 pip）
python3 -m venv .venv
.venv/bin/pip install .

# 准备清单
cp inventory.example.ini inventory.ini
# 编辑 inventory.ini，填写主机与 SSH 凭据

# 生成一个固定的访问 token 并写入环境文件（权限 600）
cat > mcp-server.env <<EOF
ANSIBLE_MCP_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
ANSIBLE_MCP_INVENTORY=$PWD/inventory.ini
ANSIBLE_MCP_PLAYBOOK_DIR=$PWD/playbooks
ANSIBLE_MCP_PORT=8080
EOF
chmod 600 mcp-server.env

# 后台启动
./ansible-mcp-server start
./ansible-mcp-server status
```

token 固定保存在 `mcp-server.env` 中，随时可以查看：`grep ANSIBLE_MCP_TOKEN mcp-server.env`。

> **不要用 `export ANSIBLE_MCP_TOKEN="$(python3 -c ...)"` 启动服务。** 这样生成的 token 只存在于执行命令的那个终端会话，换终端、断开 SSH 或交给 systemd 后就找不回来了；每次重新执行还会生成新 token，导致客户端配置失效。需要在前台调试时可以这样：

```bash
set -a; source mcp-server.env; set +a
.venv/bin/python -m ansible_mcp
```

启动后验证：

```bash
curl http://127.0.0.1:8080/healthz
# {"status":"ok"}

# 未带 Token 访问 MCP 端点应返回 401
curl -i -X POST http://127.0.0.1:8080/mcp
```

> 不设置 `ANSIBLE_MCP_TOKEN` 也能启动，但服务会告警且任何人可直接调用工具。仅限本机调试使用，切勿在无鉴权状态下暴露到公网。

## 后台运行脚本

项目根目录自带进程管理脚本 `ansible-mcp-server`（需要 bash）：

```bash
./ansible-mcp-server start    # 后台启动并等待健康检查通过
./ansible-mcp-server stop     # 停止（先发 TERM，10 秒后仍未退出则 KILL）
./ansible-mcp-server status   # 查看运行状态与健康检查（未运行时退出码 3）
./ansible-mcp-server restart  # 重启
```

脚本行为：

- 使用 `./.venv/bin/python -m ansible_mcp` 启动，不依赖 `PATH` 或手动 `activate`
- 环境变量文件按顺序查找：`$ANSIBLE_MCP_ENV_FILE` → `./mcp-server.env` → `/etc/ansible-mcp.env`，`start`/`restart`/`status` 都会加载
- PID 文件：`./run/ansible-mcp.pid`；日志：`./logs/ansible-mcp.log`（追加写入）
- 可通过环境变量覆盖：`ANSIBLE_MCP_ENV_FILE`、`ANSIBLE_MCP_PID_FILE`、`ANSIBLE_MCP_LOG_FILE`、`PYTHON_BIN`
- 停止时先发 `TERM`，最多等待 10 秒，仍未退出再 `KILL`

示例 `mcp-server.env`（已加入 `.gitignore`，权限建议 600）：

```bash
ANSIBLE_MCP_TOKEN=change-me
ANSIBLE_MCP_INVENTORY=/opt/ansible-mcp-server/inventory.ini
ANSIBLE_MCP_PLAYBOOK_DIR=/opt/ansible-mcp-server/playbooks
ANSIBLE_MCP_PORT=8080
```

脚本以 `nohup ... &` 方式在后台运行，**服务器重启后不会自动拉起**；需要开机自启时使用 systemd：

```bash
sudo tee /etc/systemd/system/ansible-mcp.service >/dev/null <<'EOF'
[Unit]
Description=Ansible MCP Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/ansible-mcp-server
EnvironmentFile=/opt/ansible-mcp-server/mcp-server.env
ExecStart=/opt/ansible-mcp-server/.venv/bin/python -m ansible_mcp
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now ansible-mcp
sudo journalctl -u ansible-mcp -f
```

使用 systemd 时不要再执行 `./ansible-mcp-server start`，避免重复启动和端口冲突；`EnvironmentFile` 指向已有的 `mcp-server.env` 即可，文件里的每行写成 `KEY=VALUE`，不要带 `export`。

## 配置项

全部通过环境变量配置：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `ANSIBLE_MCP_HOST` | `0.0.0.0` | 监听地址 |
| `ANSIBLE_MCP_PORT` | `8080` | 监听端口 |
| `ANSIBLE_MCP_TOKEN` | 空 | 访问令牌。设置后所有请求（除 `/healthz`）需携带 `Authorization: Bearer <token>` 或 `X-API-Key: <token>` |
| `ANSIBLE_MCP_READ_ONLY` | `false` | `1`/`true` 时禁用 `run_ad_hoc`、`save_playbook`、`run_playbook` |
| `ANSIBLE_MCP_ALLOWED_MODULES` | 空 | 允许 `run_ad_hoc` 使用的模块，逗号分隔，如 `ping,command,setup`；留空不限制 |
| `ANSIBLE_MCP_INVENTORY` | `<cwd>/inventory.ini` | 默认主机清单路径 |
| `ANSIBLE_MCP_PLAYBOOK_DIR` | `<cwd>/playbooks` | playbook 存放目录，不存在时自动创建 |
| `ANSIBLE_MCP_COMMAND_TIMEOUT` | `60` | 普通命令超时（秒） |
| `ANSIBLE_MCP_PING_TIMEOUT` | `30` | `ping_hosts` 超时（秒） |
| `ANSIBLE_MCP_PLAYBOOK_TIMEOUT` | `600` | `run_playbook` 默认超时（秒） |
| `ANSIBLE_MCP_MAX_TIMEOUT` | `1800` | 单次调用可传入 `timeout` 的上限（秒） |
| `ANSIBLE_MCP_MAX_OUTPUT_CHARS` | `200000` | 单次返回的最大字符数，超出截断 |
| `ANSIBLE_MCP_LOG_LEVEL` | `INFO` | 日志级别 |

## 接入 MCP 客户端

服务端点为 `http://<host>:<port>/mcp`，传输类型为 Streamable HTTP。通用配置示例：

```json
{
  "mcpServers": {
    "ansible-mcp": {
      "type": "streamableHttp",
      "url": "http://127.0.0.1:8080/mcp",
      "headers": {
        "Authorization": "Bearer <你的 ANSIBLE_MCP_TOKEN>"
      }
    }
  }
}
```

- **WorkBuddy**：在「配置 MCP」中粘贴上述 JSON 并保存，然后在列表里启用该服务，**新建会话**后生效（字段类型为 `streamableHttp`）。
- **Claude Code / Cursor 等**：按对应客户端的远程 MCP 配置格式填写 `url` 与 `headers`（部分客户端使用 `"type": "http"`）。
- 客户端连接后会自动发现 7 个工具，直接用自然语言下指令即可，例如「列出所有主机和分组」「对 web 组执行 uptime」「写一个重启 nginx 的 playbook，先校验再执行」。

如果客户端只支持 SSE，可在客户端侧使用支持 Streamable HTTP 的版本；本服务仅暴露 `/mcp` 端点。

## 工具清单

所有工具返回 JSON 文本。执行类工具的统一返回结构：

```json
{
  "ok": true,
  "exit_code": 0,
  "timed_out": false,
  "duration_ms": 1234,
  "truncated": false,
  "stdout": "...",
  "stderr": "..."
}
```

失败时返回 `{"ok": false, "error": "..."}`。

| 工具 | 作用 | 参数 | 只读模式 |
|---|---|---|---|
| `ansible_version` | 返回 `ansible --version` 首行 | 无 | 可用 |
| `list_inventory` | 列出分组、主机与变量（敏感值脱敏） | `inventory`（可选）、`include_vars`（默认 `true`） | 可用 |
| `ping_hosts` | 用 `ping` 模块测试主机连通性 | `pattern`（默认 `all`）、`inventory`（可选） | 可用 |
| `run_ad_hoc` | 对匹配主机执行临时模块 | `pattern`、`module`、`args`、`inventory`（可选）、`timeout`（可选） | **禁用** |
| `save_playbook` | 将 YAML 保存到 playbook 目录 | `file_name`、`content`、`overwrite`（默认 `false`） | **禁用** |
| `check_playbook` | 用 `ansible-playbook --syntax-check` 校验语法 | `file_name`、`inventory`（可选） | 可用 |
| `run_playbook` | 执行 playbook 并返回聚合输出 | `file_name`、`inventory`（可选）、`extra_vars`（可选对象）、`timeout`（可选） | **禁用** |

约定：

- `inventory` 省略时使用 `ANSIBLE_MCP_INVENTORY`（默认当前目录的 `inventory.ini`）。可传相对路径、绝对路径或清单目录。
- `file_name` 只能是纯文件名（如 `restart-nginx.yml`），不能带路径；文件落在 `ANSIBLE_MCP_PLAYBOOK_DIR` 内。
- `run_playbook` 的 `extra_vars` 以 JSON 对象传入，服务端转为 `--extra-vars` 参数。
- 推荐流程：`list_inventory` → `ping_hosts` → `run_ad_hoc`（只读命令）或 `save_playbook` → `check_playbook` → `run_playbook`。

## 安全说明

1. **必须设置 `ANSIBLE_MCP_TOKEN`**。`run_ad_hoc` 搭配 `shell`/`command` 模块等同于在目标机上执行任意命令。建议：
   - 通过防火墙或安全组限制来源 IP；
   - 生产环境开启 `ANSIBLE_MCP_READ_ONLY=1` 或收紧 `ANSIBLE_MCP_ALLOWED_MODULES`；
   - 或只监听 `127.0.0.1`，通过 SSH 隧道访问：`ssh -N -L 8080:127.0.0.1:8080 user@server`。
2. **凭据脱敏只覆盖返回内容**。`ansible_password`、`vault_pass`、`api_token`、`*_secret`、`*_private_key` 等变量在 `list_inventory` 中显示为 `***`；`*_file`、`*_path` 这类路径不脱敏。仍建议优先使用 SSH 私钥而非明文密码。
3. **playbook 目录是唯一可写位置**。所有写入与执行都限制在 `ANSIBLE_MCP_PLAYBOOK_DIR` 内，符号链接指向外部同样会被拒绝。
4. **审计日志**输出到标准错误，记录工具名、关键参数、退出码与耗时，不记录 playbook 正文与 `extra_vars` 的值。
5. **环境变量作用域**：清单中的 `~/.ssh/worker.pem` 按服务进程用户展开。Docker 中以 `ansible` 用户运行，对应 `/home/ansible/.ssh/worker.pem`；为避免歧义建议在清单里写绝对路径。

## Docker 部署

```bash
docker build -t ansible-mcp-server .

docker run -d --name ansible-mcp-server \
  -p 8080:8080 \
  -e ANSIBLE_MCP_TOKEN="change-me" \
  -e ANSIBLE_MCP_INVENTORY=/app/inventory.ini \
  -v "$PWD/inventory.ini:/app/inventory.ini:ro" \
  -v "$PWD/playbooks:/app/playbooks" \
  -v "$HOME/.ssh/worker.pem:/home/ansible/.ssh/worker.pem:ro" \
  ansible-mcp-server
```

镜像内置 `ansible-core`、`openssh-client`、`sshpass`，以非 root 用户 `ansible` 运行，并自带 `/healthz` 健康检查。

## 开发与测试

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

测试覆盖：Token 鉴权、只读模式、模块白名单、playbook 路径穿越与符号链接逃逸、敏感变量脱敏、子进程超时与进程组清理、输出截断、各工具参数组装，以及 MCP 协议层（初始化、`tools/list`、`tools/call`）。

目录结构：

```
src/ansible_mcp/
├── __main__.py     # 入口：python -m ansible_mcp
├── config.py       # 环境变量配置
├── executor.py     # 异步子进程执行、超时、进程组清理
├── guards.py       # 鉴权、只读、白名单、路径校验
├── inventory.py    # 清单摘要与脱敏
├── server.py       # FastMCP 应用、鉴权中间件、健康检查
└── tools.py        # 7 个 MCP 工具的实现
```

## License

[MIT](LICENSE)

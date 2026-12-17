# 多智能体办公协作系统

本目录是项目开发根目录。所有开发命令从本目录或子目录执行。项目文件、依赖、运行状态、日志、临时产物和交付材料均放在本目录内。运行 OpenClaw 时需显式指定项目独立的配置、状态和工作区路径，避免写入个人默认环境。

目标是由 Manager、Planner、Data、Writer 和 Checker 协作完成技术部和行政部季度汇报。两个场景均应保留可复现的输入、角色交接记录、审核结果和最终文档。

## 已选技术方案

- 定制轻量 Web 界面，接入 OpenClaw 原生五 Agent 协作。Python 工具负责数据处理、校验与导出。
- 优先跑通自定义 OpenAI 兼容 API，复用框架的主流厂商 API 密钥适配，预留服务商支持的订阅授权。密钥、登录令牌和个人凭据不得进入版本库或提交包。
- Windows 本机开发调试，Docker Compose 用于复现与交付。两端共用业务代码、样例数据和验收用例。

## 仓库与配置

代码仓库为 [SWAlbert-0/office-agents](https://github.com/SWAlbert-0/office-agents)，主分支为 `main`。克隆后从仓库根目录运行命令。课程原件和组内会话记录单独保留。

本地运行时将 OpenClaw 状态、会话和实际配置放入 `.runtime/`，只提交脱敏模板（如 `openclaw.example.json`）。模型凭据通过本地环境变量注入，前端只访问本项目后端。原始日志和导出文件分别放入 `logs/` 和 `outputs/`，可复现实验所需的脱敏样例另行整理。

## P0 · 网关、模型和工具验证

P0 固定 OpenClaw 2026.12.14。Windows x64 使用系统 npm 引导安装项目专用 Node 24.22.1 和网关，Docker 使用同版本官方镜像。两种方式任选其一即可独立测试。真实调用会消耗所配置服务商的额度。

从项目根目录复制 `.env.example` 为 `.env`，填写兼容 Chat Completions 的 `OFFICE_BASE_URL`（到 `/v1` 为止）、`OFFICE_MODEL` 和 `OFFICE_API_KEY`。也可以由父进程提供这三个变量。不要将个人 DSH 配置或密钥复制进代码。容器访问宿主机时，容器的 localhost 指向它自身。

### Windows x64

```powershell
./scripts/setup-p0.ps1
$node = '.\.runtime\node\node_modules\node-win-x64\bin\node.exe'
& $node --env-file-if-exists=.env scripts/p0.mjs
```

如需使用官方界面，在上面最后一行追加 `--serve`。打开 `http://127.0.0.1:18799/`，使用 `.runtime/demo/token` 中本次生成的本机网关令牌验证，选择 hello 后发送消息。该令牌具备网关管理权限，不要截图或共享。按 Ctrl+C 停止。端口被占用时可设置 `OFFICE_PORT`。

### Docker Compose

```powershell
docker compose build
docker compose run --rm p0
```

容器只在内部回环端口执行测试，无需发布端口。镜像不包含服务商密钥。仅在可信环境中运行，有 Docker 管理权限的用户能查看运行容器的环境变量。

### 验收与复核

冒烟测试会启动新的网关并依次验证就绪接口、控制面板 HTML、HelloAgent 回复和跨角色工具调用。Manager 只有发送会话消息的权限，Planner 用 `read` 读取本次生成的 96 位随机值。测试请求不包含答案，Manager 必须返回相同的值才通过。测试结束自动停止网关。

控制台打印本次运行目录。Windows 为 `.runtime/p0-…`，容器映射到宿主机 `.runtime/docker/p0-…`。启动异常时检查对应的 `console.log`。冷启动可能耗时数分钟。原始目录仅供本地调试，包含私有会话，不可整目录打包。

网关退出后，使用以下命令独立复核数据库中的实际消息顺序，将参数替换成本次宿主机目录。脚本仅输出时间、角色和动作，使用当前版本的 SQLite 表结构。遇到压缩的助手消息或重复调用时会因证据不完整或顺序不一致而拒绝通过。

```powershell
uv run --locked python scripts/verify_p0.py .runtime/p0-实际编号
```

## 分阶段开发验收

1. 验证网关、官方界面与 HelloAgent，确认兼容 API 能完成一次实际工具调用。
2. 使用同一任务编号跟踪 Manager → Planner → Data → Writer → Checker → Manager，每一跳均记录实际收发，验证审核失败后的修正与重新验收。
3. 通过定制 Web 界面提交任务、查看进度和下载报告。技术部 2026 年第二季度覆盖项目进度、考勤与成果，输出 Markdown 和 PDF。行政部 2026 年第一季度突出满意度，输出 Markdown。核对源数据并检查两次任务互不串用数据。

## Python 开发环境

使用 uv 管理 Python 3.11、项目虚拟环境和依赖。已有 3.11 时直接复用。为避免隐式下载到项目外，已关闭自动下载。若本机缺少 3.11，在项目根目录的 PowerShell 中先执行以下命令，后续新终端也需设置同一 `UV_PYTHON_INSTALL_DIR`。

```powershell
$env:UV_PYTHON_INSTALL_DIR = "$PWD\.uv-python"
uv python install 3.11 --no-bin
```

在项目根目录同步环境并验证解释器。

```powershell
uv sync --locked
uv run --locked python --version
```

用 `uv add 包名` 添加运行依赖，`uv add --dev 包名` 添加开发依赖，`uv remove 包名` 移除运行依赖。一起提交 `pyproject.toml`、`uv.lock` 和 `.python-version`。本地 `.venv`、`.uv-cache` 和 `.uv-python` 不进入版本库、镜像构建上下文或交付包。

P0 镜像仅运行网关和 Node 测试。Python 复核脚本在宿主机执行。后续业务工具容器计划使用 Python 3.11 和 `uv sync --locked --no-dev`，在容器内按同一锁文件创建 Linux 环境。

## 每个完整功能或迭代的验收

1. 在本机执行对应测试，检查输入、输出与日志。
2. 同步核对容器依赖、配置、挂载与启动命令，必要时更新，重新构建并启动容器。
3. 检查服务健康状态，在容器中复测该功能和已有关键路径。文档导出涉及中文字体时检查 PDF 显示。
4. 在提交说明或测试记录中写明两端验证结果，标注失败或未验证项。组内另行汇总会话记录。

P0 只验证两个协作角色和一个环境测试角色。五角色业务流程、审核返工和定制 Web 界面在后续阶段实现。

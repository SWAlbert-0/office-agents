# 多智能体办公协作系统

本目录是项目开发根目录。所有开发命令从本目录或子目录执行。项目文件、依赖、运行状态、日志、临时产物和交付材料均放在本目录内。运行 OpenClaw 时需显式指定项目独立的配置、状态和工作区路径，避免写入个人默认环境。

目标是由 Manager、Planner、Data、Writer 和 Checker 协作完成技术部和行政部季度汇报。两个场景均应保留可复现的输入、角色交接记录、审核结果和最终文档。

## 已选技术方案

- 定制轻量 Web 界面，接入 OpenClaw 原生五 Agent 协作。Python 工具负责数据处理、校验与导出。
- 优先跑通自定义 OpenAI 兼容 API，复用框架的主流厂商 API 密钥适配，预留服务商支持的订阅授权。密钥、登录令牌和个人凭据不得进入版本库或提交包。
- Windows 本机开发调试，Docker Compose 用于复现与交付。两端共用业务代码、样例数据和验收用例。

## 仓库与配置

代码仓库为 [SWAlbert-0/office-agents](https://github.com/SWAlbert-0/office-agents)，主分支为 `main`。克隆后从仓库根目录运行命令。课程原件和组内会话记录单独保留。

网关配置由 `scripts/p0.mjs` 生成，OpenClaw 会话、运行日志、任务数据库和输出位于 `.runtime/`，Docker 使用其 `docker/` 子目录。原始目录包含凭据、会话和用户输入，应排除在提交包之外。`evidence/` 保存筛选后的实验记录。

## 运行协作笺工作台

复制 `.env.example` 为 `.env`，填写支持工具调用的 OpenAI Chat Completions 兼容地址、模型 ID 和密钥。地址以 `/v1` 结尾。也可向启动进程注入同名环境变量。一次任务会产生多轮模型调用，使用模拟数据即可。仅限本机单用户使用，禁止将服务端口暴露至公网。

### Docker Compose

需要 Docker 的 Linux 容器引擎和 Compose V2 或更高版本。首次构建需联网下载镜像、依赖和文泉驿中文字体。用本机用户预建挂载目录，确保容器用户 UID 1000 能够读写。Windows Docker Desktop 默认支持项目路径挂载。

```powershell
New-Item -ItemType Directory -Force .runtime/docker/team,.runtime/docker/api
docker compose up --build -d --wait --wait-timeout 420
docker compose ps
```

访问 http://127.0.0.1:8000/ 。两个容器共用网络命名空间，仅向宿主机发布工作台端口。停止时用 `docker compose down`，挂载目录中的历史保留。若看到启动失败，先检查 `docker compose logs --tail 30 gateway api` 和 `.runtime/docker/team/console.log`，不要公开原始日志。

### Windows x64 开发

需要系统 Node.js 24 与 npm、uv 和 Python 3.11。准备项目依赖后启动第一终端，直到显示 `PASS Gateway`。如本机缺少 Python，请先完成下文 Python 开发环境的安装步骤。

```powershell
./scripts/setup-p0.ps1
$node = '.\.runtime\node\node_modules\node-win-x64\bin\node.exe'
& $node --env-file-if-exists=.env scripts/p0.mjs --team
```

第二终端从相同目录启动应用。访问 http://127.0.0.1:18080/ 。关闭时先等待任务完成，再依次在第二、第一终端按 Ctrl+C。

```powershell
uv sync --locked
uv run --locked python -m uvicorn office_api.main:app --host 127.0.0.1 --port 18080
```

任务数据库只允许一个进程接管。请勿使用多个 worker。中断后原有排队和执行中的任务会标为失败，避免重复扣费。中文字体由 `config.yaml` 定义，可通过 `OFFICE_CJK_FONT` 指向可嵌入的中文 TrueType 字体。

### 复现场景与核对

1. 输入“生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF”。核对 4 个项目中 3 项已完成、1 项进行中，出勤 588/600 人日，出勤率 98%，成果 3 项。下载两个文件核对中文和内容。
2. 输入“生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown”。核对 360 件服务、10 份有效问卷、8 份满意、1 份空白已排除，满意度 80%。确认未混入技术部数据。
3. 在历史任务中切换两份报告。工作台每两秒查询进度，右侧只展示通过审核的定稿。`GET /api/tasks` 和 `GET /api/tasks/{id}` 可核对事件与文件地址。

### 测试命令

```powershell
uv run --locked python -m unittest discover -s tests -v
docker build --target test -f Dockerfile.api -t office-agents-tests .
docker run --rm office-agents-tests
```

本机团队网关在线时可另行执行 `uv run --locked python -m office_flow.probe`，真实触发七次交接，验证错误数据退回、修正和复核。容器部署可用 `docker compose exec api python -m office_flow.probe`。用 `uv run --locked python scripts/trace.py .runtime/team 任务编号` 复核数据库中的原生发送与接收工具记录，容器目录改为 `.runtime/docker/team`。本机服务的 30 分钟可用性采样命令为 `uv run --locked python scripts/stability.py`。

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

P0 独立验证两个协作角色和一个环境测试角色，与五角色模式默认共用端口。并行启动时请为 P0 单独设置 `OFFICE_PORT`。

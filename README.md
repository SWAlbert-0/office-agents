# 协作笺 · 多智能体办公协作系统

在一个本地工作台里核对表格与文档、起草报告、协作审核并导出 Word、PDF 和 Markdown。首页的两张季报卡直接进入课程规定的五角色流程。使用个人或团队工作库都请只监听本机回环地址。

[全功能端到端测试指南](docs/全功能端到端测试指南.md) · [完整运行手册](docs/运行手册.md) · [本地模型验证](docs/本地模型验证.md) · [迭代记录](docs/CHANGELOG.md)

## 先打开工作台

从项目根目录运行。Python 3.11、uv 和 `uv.lock` 管理应用依赖。Windows x64 与 Linux 容器均可使用。下面是 PowerShell 示例。

```powershell
uv sync --locked
uv run --locked python -m uvicorn office_api.main:app --host 127.0.0.1 --port 18080 --no-access-log
```

打开[工作台](http://127.0.0.1:18080/)，选[新建报告](http://127.0.0.1:18080/#new)。可从空白、模板、表格、文档、自定义大纲或周期计划开始。选本地规则无需网关。个人库无登录保护，已有团队库默认沿用团队登录。启用团队空间前请阅读[权限与初始化步骤](docs/运行手册.md#启用团队空间)。同一数据目录只能启动一个服务进程。

## 复现两个规定场景

从首页选「生成技术部季报」或「生成行政部季报」。两项均需运行 OpenClaw 网关。核对预填原文、发送范围和模型来源后再确认。选择「本地规则示例」只生成普通草稿。

| 入口 | 业务检查 | 输出 |
| --- | --- | --- |
| [技术部 2026 Q2](http://127.0.0.1:18080/quick.html?scene=tech) | 4 个项目中 3 个完成、1 个进行中，588/600 人日，出勤率 98%，3 项成果 | Markdown、PDF |
| [行政部 2026 Q1](http://127.0.0.1:18080/quick.html?scene=admin) | 回收 11 份，空白 1 份，8/10 满意，满意度 80%，办理量 360 件单列 | Markdown |

### 在线网关

使用 Docker Engine 与支持 `!override` 的 Compose 2.24.4 以上版本。没有 `.env` 时按 `.env.example` 配置模型和端点。默认示例为 MiniMax 中国站的 DeepSeek Flash，仅使用对应服务的订阅密钥。密钥放在当前进程环境变量 `OFFICE_API_KEY`，见[隐藏输入说明](docs/运行手册.md#用-minimax-中国站-m-plan-调用-deepseek-flash)。

```powershell
docker compose build
docker compose run --rm p0
docker compose up -d --wait --wait-timeout 420 gateway api
```

P0 调用真实模型检查 HelloAgent 和随机文件交接。再访问[容器工作台](http://127.0.0.1:8000/)，宿主机独立服务和容器工作库分开。使用完成后执行 `docker compose down`。原始网关状态和令牌留在 `.runtime/`，禁止打包或截图。Windows 直接启动网关的步骤见[运行手册](docs/运行手册.md#windows-x64-开发)。

### 本机开源模型实验

需要 Node 24、OpenClaw 2026.12.14、回环监听的 Ollama 和至少一个具备 completion 能力的本机模型。工作台的「模型与服务」会从 Ollama 动态读取已安装模型，`qwen3.5:4b` 只是默认推荐值。Windows x64 可执行 `scripts/setup-p0.ps1` 安装项目内网关。仅语义检索需要 `bge-m3:latest`。命令不下载权重。先运行 P0，再独立观察两种纠错模式。

```powershell
node scripts/p0.mjs --ollama
node scripts/p0.mjs --ollama --probe
node scripts/p0.mjs --ollama --probe --assisted
```

第三条启用 Data 核算和 Checker 复核插件。失败时查看临时目录中的 `result.json`。按[本地模型验证](docs/本地模型验证.md)另启五角色网关和独立个人应用。默认 Compose 不能直接访问仅监听宿主机回环地址的 Ollama。模型调用可能出错，交付前必须核对数据与引文。

## 选择智能建报方式

在「智能建报」核算预览中选择起草方式。默认本地规则无需模型。左侧导航的「模型与服务」可以选择本地规则、本机模型或在线模型，在线服务填写兼容 OpenAI Chat Completions 的地址、模型和 API Key，并在保存前测试连接。页面只显示是否已配置 Key，不回显原值。本机模型直接访问本机 Ollama 上选定且具备 completion 能力的模型，不要求 OpenClaw。`qwen3.5:4b` 只是默认推荐值。选择「五角色协作」则由现有 OpenClaw 网关进行角色交接，可使用已配置的本机或在线模型。课程季报入口仍需真实网关。

两种模型路线都要确认大纲。规划阶段只传已选文档的摘录编号，确认后才会发送单独授权的原句。使用统计表和制度摘录的混合样例时，本机模型选择跟进建议，具体统计、逐月事实及可核实的制度对照由程序生成。审核器会按同一期间复核低分份数、满意份数、有效问卷数、满意度和考勤差额，季度合计不能替代月度值。直连同一个模型多次检查不能代替他人复核。示例与复现见[本机模型说明](docs/本地模型验证.md#第十三轮本机混合建报)。

## 中断后继续处理

季报和改写遇到模型中断且已有合格结果时，可核对范围后继续。系统另建后续任务，逐步核验已保存的答复，重复确认只对应同一后续任务。明确退回、版本变化或资料不一致时请先处理具体问题。未确认的模型请求可能再次计费。详见[可靠性与续办](docs/CHANGELOG.md#第十二轮可靠性与续办)。

选区改写仅使用所选原文、改写要求与资料类型，不向模型附带统计摘要。需要结合统计数据时请用分节改写。季报审核允许补充与事实相符的建议和拟负责岗位。审核给不出具体理由时会停止，保留原文。

## 核对初稿和版面

- 在智能建报的「审核初稿」和「验收报告」中展开分项结果，分别查看统计口径、原文与出处、结论与依据。表达建议单列，只有前三项的冲突会触发业务返工。带业务插件的模型需提供分项判断，本地规则仅显示程序检查。课程季报沿用独立的底稿比对和模型验收流程。
- 在编辑器打开「成品对照」，停笔约一秒即可核对当前内容的真实 PDF。基础稿、专业稿均可使用，窄屏可在正文和成品间切换。预览不保存正式版本，交付前请保存并确认版本号。Word 的分页取决于客户端。
- [课程录制与稳定性复现](docs/运行手册.md#课程录制与稳定性)说明如何用已有本机模型在空库中录制两条原始需求、采样和核对下载件。模型回复有随机性，成功与失败按每次运行分别记录。

## 协作与审核

- FastAPI 接收请求，SQLite 记录任务、角色活动和阶段成果。五角色按 Manager → Planner → Data → Writer → Checker → Manager 交接。智能建报在大纲确认时暂停，失败可从原步骤继续，或另开本地规则副本。重启不会自动重放模型任务。
- OpenClaw 原生 `sessions_send` 和 `read` 完成交接。`plugins/office-metrics/` 给 Data 和 Checker 分别注册只读统计与核验工具。业务授权绑定角色和本次收件会话。程序复核结果，缺少预期工具记录或存在数值冲突时拒绝放行。文档、项目和服务量没有可用的考勤或问卷比例时沿用其他校验。
- `config.yaml` 决定课程模拟数据路径、口径和中文字体。`scripts/p0.mjs` 生成隔离的 `openclaw.json`。工作台可显示当前网关来源，切换模型需要改启动配置。没有自动从本地切换到在线模型。
- 协作面板通过 SSE 展示状态、耗时、尝试和返工。断线后按任务内序号补取，连续失败会改用增量轮询。活动记录只展示核准的状态字段。
- 正文和大纲的自动暂存与正式版本分开。看到「已暂存」后可在同一账号恢复，旧版本需要比较差异。断网或关页过快可能无法保留最后输入。个人偏好在本次确认时可选用。知识库默认按字面搜索，选用本机语义检索前逐次授权，引用原文还须单独勾选。

## 测试与证据

```powershell
uv run --locked python -m unittest discover -s tests
uv run --locked python -m unittest discover -s scripts -p 'test_*.py'
node --test scripts/test_metrics.mjs scripts/test_ollama.mjs
uv run --locked python scripts/check_review.py
uv run --locked python scripts/check_sideproof.py
uv run --locked python scripts/check_home.py
uv run --locked python scripts/check_writing.py
uv run --locked python scripts/check_activity.py
```

Chrome 测试需安装[手册所列的本机依赖](docs/运行手册.md#测试命令)，使用隔离工作库。模型测试另行运行。在 Bash 下执行 `bash scripts/check_flash.sh --live probe` 和 `bash scripts/check_flash.sh --live tech admin mixed section selection` 会消耗订阅额度。`--preflight` 使用固定回复，仅供协议验证。检查业务与原生证据时分别查看 `checks_passed`、`business_tools`、`tools_matched` 和 `passed`。

开发命令、运行状态和交付资料均保留在项目目录内。不要上传 `.env`、`.runtime/`、原始日志、模型权重、工作库或个人资料。`outputs/` 下已封存的审阅材料对应各自版本。新版课程报告与视频须以同一候选版本重新验收。

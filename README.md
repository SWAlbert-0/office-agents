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

## 首轮开发验收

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

Docker 构建计划使用 Python 3.11 和 `uv sync --locked --no-dev`，在容器内按同一锁文件创建 Linux 环境。容器验证待首个可运行功能完成后执行。

## 每个完整功能或迭代的验收

1. 在本机执行对应测试，检查输入、输出与日志。
2. 同步核对容器依赖、配置、挂载与启动命令，必要时更新，重新构建并启动容器。
3. 检查服务健康状态，在容器中复测该功能和已有关键路径。文档导出涉及中文字体时检查 PDF 显示。
4. 在提交说明或测试记录中写明两端验证结果，标注失败或未验证项。组内另行汇总会话记录。

已验证 Windows 本机 Python 环境。业务服务启动与测试命令待实现后补充。

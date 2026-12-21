<div align="center">

# 协作笺 · 多智能体智能办公报告协作系统

**OpenClaw 五角色原生协作 × 本地优先报告工作台**

在一个仅监听本机回环地址的工作台内，完成可复算数据统计与校验、多源表格与文档核对、五角色智能起草、独立审核定稿与 Word / PDF / Markdown 同源导出。

<p>
  <a href="docs/全功能端到端测试指南.md">全功能测试指南</a> ·
  <a href="docs/运行手册.md">完整运行手册</a> ·
  <a href="docs/本地模型验证.md">本机模型验证</a> ·
  <a href="docs/CHANGELOG.md">迭代记录</a>
</p>

<p>
  <code>Python 3.11</code> ·
  <code>FastAPI + SQLite</code> ·
  <code>Node.js 24</code> ·
  <code>OpenClaw 2026.12.14</code> ·
  <code>354 Python + 5 Node Tests</code> ·
  <code>Docker Compose</code>
</p>

<br/>

<img src="docs/images/workbench-home.png" alt="协作笺工作台首页" width="100%"/>

*工作台首页：顶部直达课程五角色双场景入口与实时模型状态，下方支持一句话起草报告、进度总览与资料库管理。*

</div>

---

## 核心特性

| 能力维度 | 关键设计 | 解决的工程痛点 |
| --- | --- | --- |
| **可复算数据统计与校验** | CSV / XLSX / TSV / TXT / DOCX 与本地台账解析、加权口径计算、事实句与数字频次双层校验全部由 Python 与原生工具执行 | 杜绝大模型“拍脑袋算百分比”、漏滤跨部门/跨季度干扰记录或把空白问卷误计入分母 |
| **五角色原生协作** | `Manager → Planner → Data → Writer → Checker → Manager` 跨会话交接，配随机回执防伪、单步一次性插件授权（`office_calculate` / `office_verify`）与限次返工 | 防止模型口头假装完成交接或绕过核算；内置 OpenClaw 启动瞬态 `AgentDatabaseAdmissionError` 退避自愈重试 |
| **三引擎与凭据分离** | **本地规则（零模型）** / **本机 Ollama 离线** / **在线兼容 API**；参考 Pi Agent 将目录（`models.json`）与密钥（`auth.json`）分离，DNS 固定防 SSRF | 兼顾零隐私外泄与在线高质量生成；模型配置接口纯本地读取（`6–31 ms`），界面与日志永不回显密钥 |
| **完整报告与团队审核** | 富文本编辑、批注、选区改写、A4 成品对照、周期报表排期、个人写作偏好；团队模式支持 PBKDF2（60 万次）鉴权、CSRF 防护、版本锁与独立审核人隔离 | 打通从草稿到正式定稿的真实办公闭环；强制禁止作者与协作者自审，普通成员对模型配置自动只读（0×403） |

---

## 页面实景展示

### 1. 五角色端到端双场景实测（实时追踪 + 原始计算依据）

提交汇报需求后，系统通过 SSE / 增量追踪实时展示五个角色的交接步骤、耗时与审核状态；报告右侧同步展开可逐条核对的计算公式与原始样本明细，验收通过后一键下载同源成品。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/scene-tech-q2.png" alt="技术部 2026Q2 季报实测"/>
      <p align="center"><strong>场景一 · 技术部 2026Q2（Markdown + PDF）</strong><br/><sub>588 / 600 人日 = 98%（月度考勤明细可展开）· 24 条协作事件 · 实测 73.6s</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/scene-admin-q1.png" alt="行政部 2026Q1 季报实测"/>
      <p align="center"><strong>场景二 · 行政部 2026Q1（Markdown）</strong><br/><sub>8 / 10 有效问卷 = 80%（空白 S11 自动排除）· 24 条协作事件 · 实测 45.4s</sub></p>
    </td>
  </tr>
</table>

### 2. Pi-style 模型控制台与可扩展自定义服务

左侧清晰分组展示本地引擎、内置模板与自定义连接；右侧只呈现当前选中连接的配置。支持在线连接测速（展示真实 `elapsed_ms`）、Ollama 不可达 / 0 模型 / 可用模型四态精确区分，以及任意 OpenAI-compatible / Anthropic-compatible 服务的图形化新增与删除。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/models-console.png" alt="模型与服务控制台"/>
      <p align="center"><strong>模型控制台（<code>#models</code>）</strong><br/><sub><code>models.json</code> 与 <code>auth.json</code> 凭据分离 · MiniMax DeepSeek-Flash 连接实测 157 ms</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/models-add.png" alt="添加自定义模型服务"/>
      <p align="center"><strong>可扩展服务添加（<code>#models/add</code>）</strong><br/><sub>支持内置模板一键预填或自定义端点，测试通过后保存为默认连接</sub></p>
    </td>
  </tr>
</table>

### 3. 报告编辑器、个人写作偏好与隐私边界指南

任务成果可一键导入报告工作台继续修订、批注、专业排版并导出 Word / PDF / Markdown；个人写作偏好支持实时生效预览与按次勾选授权；使用指南集中说明四阶段工作流与三引擎数据去向。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/editor-workbench.png" alt="报告编辑器"/>
      <p align="center"><strong>富文本报告编辑器（<code>#edit</code>）</strong><br/><sub>大纲导航 · 批注与选区改写 · A4 成品对照 · 三格式同源导出</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/writing-prefs.png" alt="个人写作偏好"/>
      <p align="center"><strong>个人写作偏好（<code>#writing</code>）</strong><br/><sub>行文语气、表达习惯与补充偏好实时预览 · 乐观锁版本号防冲突</sub></p>
    </td>
  </tr>
</table>

<details>
<summary>展开查看：使用指南与三引擎隐私边界说明（<code>#guide</code>）</summary>
<br/>
<p align="center">
  <img src="docs/images/guide-overview.png" alt="使用指南页面" width="88%"/>
</p>
</details>

---

## 系统体系结构

系统采用 **“双层控制权”** 分层设计：Python 流程层与确定性业务工具掌控状态机、数据口径、随机回执、限次返工与权限门禁；隔离 OpenClaw 网关掌控五角色工作区沙箱、持久化会话、跨角色 `sessions_send` 通信与原生业务工具调用。

<p align="center">
  <img src="docs/images/architecture.jpg" alt="协作笺 · 多智能体办公报告协作系统体系结构" width="96%"/>
</p>

<details>
<summary>展开查看：Mermaid 文本拓扑源码</summary>

```mermaid
flowchart TB
    UI["浏览器原生 ES 模块工作台 (web/)<br/>工作台 · 数据中心 · 知识库 · 编辑器 · #models · #writing · #guide"]

    subgraph API["FastAPI 应用与确定性业务层"]
        direction LR
        SRV["接口与团队鉴权 (office_api/)<br/>任务队列 · PBKDF2/CSRF · 独立审核锁"]
        FLOW["流程控制 (office_flow/)<br/>路由 · 随机回执 · 返工 · 启动退避重试"]
        TOOLS["确定性工具 (office_tools/)<br/>多源清洗 · 口径核算 · PDF/Word/MD 导出"]
    end

    STORE[("本机持久化与凭据隔离<br/>SQLite (个人/团队库) · config.yaml<br/>models.json (无密钥) · auth.json (0600)")]

    subgraph GW["隔离 OpenClaw Gateway (Node.js 24 · 显式角色归属)"]
        direction LR
        M["Manager<br/>拆解与验收"] --> P["Planner<br/>大纲规划"]
        P --> D["Data<br/>office_calculate"]
        D --> W["Writer<br/>受约束撰写"]
        W --> C["Checker<br/>office_verify"]
        C -. "审核退回 (限 1 轮)" .-> W
        C --> M
    end

    subgraph ENG["三引擎推理边界"]
        direction LR
        E1["本地规则<br/>零模型 · 资料不出本机"]
        E2["本机 Ollama<br/>127.0.0.1:11434 · 离线推理"]
        E3["在线兼容服务<br/>HTTPS · DNS 固定防 SSRF"]
    end

    UI <-->|"同源 HTTP / SSE"| API
    API <--> STORE
    FLOW <-->|"回环 HTTP + 收件文件 + 一次性授权"| GW
    TOOLS --> E1
    GW --> E2
    GW --> E3
```

</details>

---

## 快速开始

> **环境要求**：Python 3.11 + [`uv`](https://docs.astral.sh/uv/)（本机报告工作台必需）；如需运行 OpenClaw 五角色网关，另需 Node.js 24+ 或 Docker Compose 2.24.4+。所有服务默认仅监听本机回环地址 `127.0.0.1`。

### 方式一：本机极速启动（个人 / 团队报告工作台）

从仓库根目录运行（PowerShell 示例），**零密钥即可体验**资料导入、统计核算、编辑器排版与三格式导出：

```powershell
uv sync --locked
uv run --locked python -m uvicorn office_api.main:app --host 127.0.0.1 --port 18080 --no-access-log
```

打开浏览器访问 [http://127.0.0.1:18080/](http://127.0.0.1:18080/)：
- **零模型体验**：点击 [新建报告](http://127.0.0.1:18080/#new) 或 [示例报告大纲](http://127.0.0.1:18080/#new/tech/sample)，选择「本地规则」直接生成并编辑、导出报告。
- **启用在线五角色网关**：在页面左下角打开 [模型与服务](http://127.0.0.1:18080/#models) 配置兼容服务（如 MiniMax M Plan `DeepSeek-Flash`）并点击「测试连接 → 保存为默认连接」，再另开终端拉起隔离 OpenClaw 网关（自动读取 `models.json` + `auth.json`）：
  ```powershell
  node scripts/p0.mjs --team
  ```
- **启用多账号团队空间**：设置 `OFFICE_MODE=team` 后启动 Uvicorn，详见 [运行手册 · 启用团队空间](docs/运行手册.md#启用团队空间)。

### 方式二：Docker Compose 双容器一键复现

容器模式将 OpenClaw 网关与 Python 业务服务拆分为两个容器（共享回环网络与受控团队卷），适合干净环境交付与验收：

```powershell
Copy-Item .env.example .env    # 填写兼容模型端点、模型名与密钥（绝不纳入 Git）
docker compose build
docker compose run --rm p0     # P0 连通性验证：HelloAgent 与随机回执跨会话交接
docker compose up -d --wait --wait-timeout 420 gateway api
```

启动完成后访问 [http://127.0.0.1:8000/](http://127.0.0.1:8000/)；使用完毕执行 `docker compose down`。

### 方式三：本机开源模型（Ollama）离线实验

需本机运行回环监听的 Ollama（`http://127.0.0.1:11434`）并至少拉取一个具备 `completion` 能力的模型（默认推荐 `qwen3.5:4b`，语义检索可选 `bge-m3:latest`）。Windows x64 可通过 `scripts/setup-p0.ps1` 安装项目隔离网关：

```powershell
node scripts/p0.mjs --ollama                  # 本机 Ollama 网关连通验证
node scripts/p0.mjs --ollama --probe          # 纯模型纠错探针
node scripts/p0.mjs --ollama --probe --assisted  # 启用 Data/Checker 原生业务插件
```

完整步骤与本地模型对比数据见 [本地模型验证.md](docs/本地模型验证.md)。

---

## 课程规定双场景实测基线

首页「课程季报演示」卡片与独立页 `quick.html` 完整覆盖课程 5.4.3 两个端到端场景（以下为 `v1.0-code-freeze` 基线 + 隔离 OpenClaw 五角色网关 + MiniMax `DeepSeek-Flash` 实测结果）：

| 场景入口 | 固定业务需求与核对口径 | 实测耗时 / 事件 | 导出产物 |
| --- | --- | --- | --- |
| **[技术部 2026 Q2](http://127.0.0.1:18080/quick.html?scene=tech)** | 过滤跨部门及非 Q2 干扰；4 项目（3 完成 / 1 进行中）；4–6 月汇总出勤 `588 / 600 = 98%`；3 项成果 | `73.6 s` · 24 条事件 · 一次通过 | Markdown + 中文 PDF |
| **[行政部 2026 Q1](http://127.0.0.1:18080/quick.html?scene=admin)** | 回收 11 份问卷、排除空白 1 份（S11），有效 10 份中 ≥ 4 分 8 份，满意度 `80%`；办理量 360 件单列 | `45.4 s` · 24 条事件 · 一次通过 | Markdown |

---

## 项目目录结构

```text
office-agents/
├─ office_api/              # FastAPI 接口层：任务队列、模型配置(SSRF防护)、团队鉴权/审核、知识库、周期报表
├─ office_flow/             # OpenClaw 跨会话调度、随机回执防伪、启动退避重试、断点续办、直连 Ollama
├─ office_tools/            # 确定性业务内核：多源数据清洗、统计核算、图表与 A4 校样、PDF/Word/MD 导出
├─ plugins/office-metrics/  # OpenClaw 原生业务工具插件（office_calculate / office_verify 单步授权）
├─ web/                     # 零构建原生 ES 模块前端（工作台、编辑器、#models、#writing、#guide、quick.html）
├─ scripts/                 # 隔离网关启动器 (p0.mjs)、凭据解析器 (provider-config.mjs)、录屏与验收脚本
├─ fixtures/                # 两部门脱敏模拟业务数据（CSV / TXT / DOCX / 本地汇总 JSON）
├─ evidence/                # 模块 1–3 脱敏实测证据（单角色、双角色、五角色返工、Windows/Docker 对比）
├─ tests/                   # 354 项 Python 单测 + 5 项 Node 配置单测
├─ docs/                    # 运行手册、全功能端到端测试指南、本地模型验证、迭代日志与界面截图
├─ config.yaml              # 业务数据源、统计口径阈值与中文字体映射配置
└─ compose.yaml             # Docker Compose 双容器编排与健康检查配置
```

---

## 自动化测试与质量验证

```powershell
# 1. 全量 Python 单元测试（354 项通过，2 项跳过）
uv run --locked python -m unittest discover -s tests

# 2. 凭据分离与原生工具 Node 单元测试
node --test tests/test_provider_config.mjs scripts/test_metrics.mjs scripts/test_ollama.mjs

# 3. 脚本级回归测试与工作台专项自检
uv run --locked python -m unittest discover -s scripts -p "test_*.py"
uv run --locked python scripts/check_review.py
uv run --locked python scripts/check_sideproof.py
uv run --locked python scripts/check_home.py
uv run --locked python scripts/check_writing.py
uv run --locked python scripts/check_activity.py
```

> 如需完整走通“数据导入 → 知识库摘录 → 智能建报 → 编审导出 → 团队复核”离线全流程，请直接对照 [全功能端到端测试指南](docs/全功能端到端测试指南.md) 逐步操作。

---

## 安全边界与使用须知

- **仅限本机受信任环境**：默认监听 `127.0.0.1`，不建议直接暴露到公网或不可信多租户主机；同一数据目录切勿同时启动多个服务进程。
- **凭据与运行态隔离**：在线 API Key 单独保存在 `.runtime/api/auth.json`（不写入 `models.json`），网关状态与令牌保存在 `.runtime/team/`。**分享仓库、截图或打包交付时，务必排除 `.env`、`.runtime/`、`auth.json`、数据库文件与本地工作草稿**。
- **二次确认与人工复核**：每次向外部在线模型发送数据前均弹出范围确认框；未勾选的知识库原文绝不外发；模型回复具有概率性，正式汇报交付前请以工作台呈现的原始计算依据为准进行人工核对。

---

## 文档导航

- [docs/全功能端到端测试指南.md](docs/全功能端到端测试指南.md) — 四文件离线全功能走查手册与预期验证结果
- [docs/运行手册.md](docs/运行手册.md) — 个人/团队模式初始化、权限矩阵、周期报表、排版导出与 Docker 运维详述
- [docs/本地模型验证.md](docs/本地模型验证.md) — Ollama 离线模型能力检测、直连与五角色混合建报实测记录
- [docs/CHANGELOG.md](docs/CHANGELOG.md) — 各阶段架构演进与核心可靠性加固记录

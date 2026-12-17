# HarnessPRD

HarnessPRD 是基于 FastAPI、LangChain 和 React 的多 Agent 需求澄清与研发文档生成平台。本版本在已有工作台上扩展了需求追踪、跨文档一致性检查和局部修订。它把表单和多轮对话整理成 PRD，再根据用户确认的版本生成接口文档和开发提示词。

我关注的是需求交接中的两个问题。一条规则在三份文档里是否表达一致？需求修改后，哪些结论还能沿用？项目把版本依赖、原文证据和人工确认放在同一个方案里，方便开发前逐条核对。

[运行截图](#运行截图) · [本地运行](#本地运行) · [测试与评测](#测试与评测) · [项目来源](#项目来源与二次开发) · [输入示例](skills/prd-generator/references/examples/friend-circle-copywriter.input.json) · [PRD 示例](skills/prd-generator/references/examples/friend-circle-copywriter.output.md) · [评测案例](evals/README.md)

## 一条审批规则如何传到开发环节

在[内部审批流案例](evals/cases/approval-001/v1/input.json)中，员工提交采购申请后，需要经过三级审批。假设 PRD 规定“驳回必须填写理由”，接口却允许空理由，前端和后端就可能实现出两套规则。

这条规则的验收标准见 [`APPR-R03`](evals/cases/approval-001/v1/requirements.json)。下面是三份文档各自需要满足的要求。

| 交付物 | 需要回答的问题 | 验收要点 |
| --- | --- | --- |
| `PRD.md` | 审批人驳回后，申请进入什么状态？ | 任一节点驳回即终止流程，整单变为“已驳回”。 |
| `API-Docs.md` | 调用方绕过页面直接提交，规则还成立吗？ | 驳回操作要求填写理由，缺少理由时不能完成驳回。 |
| `Prompts.md` | AI 编程工具应实现哪些交互和校验？ | 明确驳回理由必填，并处理驳回后不再流转的情况。 |

在已保存的方案里打开 **需求追踪与一致性检查**，从摘要、用户澄清、PRD 基线或导入的 PRD 提取待确认项。把驳回规则确认后，选择 **开始增量检查**，就能在矩阵里查看每份适用文档的判定和引用。这里的在线需求编号由方案分配，`APPR-R03` 是离线评测清单中的编号。

## 运行截图

下面用一个权限冲突演示如何从需求定位到原文。PRD 和开发提示词都规定“仅管理员可导出”，API 文档却写成“普通用户可以导出”。展开 `REQ-001` 的证据，可以直接比较三份文档的第 4 行。

![需求追踪矩阵展开导出权限的三份原文证据](docs/images/trace-matrix.png)

| 核对跨文档冲突 | 确认规则后预览 API 文档的局部修订 |
| --- | --- |
| ![一致性问题与原文定位](docs/images/consistency.png) | ![修订前后的行级差异](docs/images/revision.png) |

以上截图来自本地运行的前端和 FastAPI，使用临时数据库及[回归测试中的模拟模型](backend/tests/test_trace.py)。修订示例按“仅管理员可导出”返回固定片段。截图中的覆盖率、调用量和耗时仅用于演示界面，不能衡量真实模型的效果。

<details>
<summary>查看工作台和 PRD 版本管理</summary>

工作台选择了“评测·审批流”。第二张图通过“我有 PRD”导入仓库中的[文案助手示例](skills/prd-generator/references/examples/friend-circle-copywriter.output.md)，可在审阅后确认基线。

![工作台载入审批流案例](docs/images/workbench.png)

![导入的 PRD、版本历史与基线确认](docs/images/prd-review.png)

</details>

## 系统架构

```mermaid
flowchart TD
    UI["React 工作台 /v2"] -->|表单和多轮对话| Chat["FastAPI 澄清与摘要回填"]
    Chat -->|摘要差异确认| UI
    UI -->|提交任务| Jobs["asyncio 任务执行器"]
    Jobs --> Gen["文档生成与评审"]
    Jobs --> Trace["需求追踪与一致性检查"]
    Skills["YAML 绑定和 Skill 文件"] --> Gen
    Gen --> Model["LangChain 模型客户端"]
    Trace --> Model
    Chat --> Model
    Trace --> DB
    Jobs --> DB[("SQLite 方案、任务和文档版本")]
    Jobs -->|SSE 快照与增量| UI
    UI -->|确认局部修订| Patch["预览和版本校验"]
    Patch --> DB
```

| 层次 | 技术选择与职责 |
| --- | --- |
| 前端 | React 18、TypeScript、Vite 和 Tailwind CSS。[`AppV2`](frontend/src/AppV2.tsx) 管理方案、摘要差异与文档阶段，[`useGenerationJob`](frontend/src/hooks/useGenerationJob.ts) 负责恢复任务。 |
| 服务端 | FastAPI 和 Pydantic 校验请求与结构化评审结果。[`asyncio` 后台任务](backend/services/job_runner.py) 让文档生成可以独立于浏览器连接继续运行。 |
| 状态与事件 | [SQLite](backend/db/database.py) 保存版本、需求修订、任务和预览。进程内队列向 SSE 订阅者分发实时事件，单机运行无需单独部署消息服务。 |
| 模型与材料 | [LangChain](backend/services/llm_factory.py) 接入 Anthropic 和 OpenAI 兼容服务。[Skill 加载器](backend/services/skill_loader.py) 按任务读取模板与规则，流程分支由 Python 控制。 |

## Agent 如何协作

1. **澄清与回填**。表单生成初始摘要。对话回复中的待确认问题与正文分开展示。模型回填摘要后，页面先比较差异，有变动时交给用户确认。完整性得分用于提示缺口，创建 PRD 任务时检查摘要是否存在。
2. **Writer 起草**。V2 的 [DocumentService](backend/services/document_service.py) 将摘要、补充对话、写作规则和模板交给模型，流式返回初稿。旧版对话生成入口使用 [PrdWriterAgent](backend/services/prd_writer_agent.py)。
3. **Reviewer 评审**。[PRD 评审](backend/services/prd_review_agent.py) 对照需求上下文给出结论和问题列表。[解析器](backend/services/review_result_utils.py) 拒绝重复字段，高风险问题会阻止直接通过。评审输出经修复和重新评审仍不可用时，任务失败并保留草稿。
4. **Rewriter 按需改写**。有效评审未通过时，生成流程把初稿和评审意见交给模型改写一次。Rewriter 是流程中的一个步骤，改写后没有第二轮自动评审。用户核对最终文本后确认 PRD 基线。
5. **下游交付**。基于已确认的 PRD 生成接口文档和开发提示词，也可跳过接口文档。两者各自保留草稿和评审意见，由用户决定是否优化。[结构检查](backend/services/quality_gate.py) 另行核对章节、接口条目和 MVP 对应关系。

## 关键实现

### 同一条需求怎样判定覆盖

[需求清单](backend/services/trace/requirements.py) 保存原文来源、适用文档和修订号。编辑后需要重新确认，拆分和合并会保留原条目的关联。只有已确认的需求进入矩阵。

[一致性检查](backend/services/trace/reviewer.py) 先用规则比对字段类型、权限、请求方式等明确约束，再把相关章节交给模型。程序在本批材料和[原文](backend/services/trace/evidence.py)中核对引用，记录版本、行号与字符范围。只看过部分章节时，模型声称“遗漏”会先记为未知，再扩大检索范围。用户确认过的规则彼此矛盾时，需要先由用户决定哪条有效。

### 修改文档后哪些结果会失效

- [基线校验](backend/services/delivery_guards.py) 同时检查版本标识、版本号、正文和内容哈希。生成时记录 `derived_from`。例如接口文档依赖 PRD v2，当前 PRD 已到 v3，页面和交付包的 `manifest.json` 都会提示复核。
- [检查快照](backend/services/trace/runs.py) 包含文档版本、已确认需求修订号、摘要、基线和评审配置等信息。检查期间来源变化，结果保留为历史记录。完整重新检查会跳过上次结果的复用。
- [局部修订](backend/services/trace/revision.py) 先生成差异预览。有证据时替换原文片段，缺少目标引文时追加段落。确认应用时重新检查来源和原文，写入新版本。修改 PRD 后需重新确认基线。

### 刷新页面和任务失败如何处理

同一方案同时只允许一个等待中或运行中的后台任务。重复提交返回 HTTP 409 和已有任务编号。[任务订阅](backend/api/jobs.py) 先发送包含草稿的快照，再发送增量。切到改写阶段时单独保存初稿，避免把两版正文拼在一起。

[前端](frontend/src/utils/jobStream.ts) 断线后先查询任务状态，必要时最多重连三次。重连只订阅原任务。手动重试失败任务会创建新任务，生成任务核对原目标版本，一致性检查重新读取当前输入。

### 模型用量和 Skill 配置

[输入预算](backend/services/token_estimator.py) 取步骤限额与模型上下文扣除预留输出后的较小值。默认告警，设置 `TOKEN_BUDGET_MODE=reject` 时，估算占用超过 95% 会拒绝调用。[运行摘要](backend/services/llm_metrics.py) 汇总各步骤耗时、调用次数和服务商返回的 Token 用量。流式响应末块缺少用量时，统计值可能偏低。

[任务绑定](config/skills.yaml) 分别配置生成和优化任务。加载器按优先级读取启用的 Skill，按角色组织说明、模板、规则和示例。绑定和清单有进程内缓存，修改后重启后端。材料正文在装配时重新读取。

## 本地运行

使用 Python 3.12、Node.js 20 和 npm。获取源码后，从仓库根目录打开两个终端。若系统使用 `python3` 命令，请用它创建虚拟环境。

```powershell
git clone https://github.com/wang299233/AI-.git
Set-Location .\AI-
```

只想先看界面时，可以保留示例中的空密钥。启动后选择 **我有 PRD**，粘贴 [PRD 示例](skills/prd-generator/references/examples/friend-circle-copywriter.output.md)，点击 **进入 PRD 环节**。使用模型澄清、生成、检查和修订前，请配置可用服务，这些操作可能产生费用。

### 1. 配置后端

```bash
cd backend
python -m venv .venv
```

| 环境 | 激活虚拟环境 | 首次创建本地配置（已有 .env 时跳过） |
| --- | --- | --- |
| Windows PowerShell | `.\.venv\Scripts\Activate.ps1` | `Copy-Item .env.example .env` |
| macOS / Linux | `source .venv/bin/activate` | `cp .env.example .env` |

Windows 若有多个 Python 版本，可在 `backend` 用 `py -3.12 -m venv .venv` 建环境。若无法激活，直接将本节后续命令中的 `python` 换成 `.\.venv\Scripts\python.exe`。

参考[配置示例](backend/.env.example)，在 `backend/.env` 中选择一种服务，并将 `DEFAULT_LLM_MODEL` 设为账号可用的模型名。`backend/.env` 会覆盖同名系统环境变量，配置变更后请重启后端。

| 模型服务 | `DEFAULT_LLM_PROVIDER` | 需要配置的变量 |
| --- | --- | --- |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` |
| OpenAI 或兼容服务 | `openai` | `OPENAI_API_KEY`，使用自定义地址时填写 `OPENAI_BASE_URL` |

在已激活虚拟环境的终端安装依赖并启动服务。

```bash
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload --port 8000
```

打开 [健康检查](http://localhost:8000/health) 或 [API 文档](http://localhost:8000/docs)。SQLite 数据库会自动创建在 `backend/data/sessions.db`。

### 2. 启动前端

在仓库根目录打开第二个终端。

```bash
cd frontend
npm ci
npm run dev
```

打开 [V2 工作台](http://localhost:5173/v2) 创建项目，或在[方案列表](http://localhost:5173/v2/list)中继续之前的工作。若端口被占用，请使用终端显示的 `Local` 地址。

### 3. 复现审批流案例

选择 **从零创建 PRD**，在“评测冻结”区域选择 **评测·审批流**，点击 **开始澄清对话**，不补充新规则，直接选择 **生成 PRD**。核对后确认需求基线，依次生成接口文档和提示词。导出 ZIP 后对照上表检查三份文档，在 `manifest.json` 中查看版本依赖。交付包还包含需求清单、追踪矩阵和一致性报告。

依赖与模型配置准备好后，也可以从根目录运行 `python run_local.py` 启动两个服务，输入 `Q` 回车可关闭。脚本会检查并尝试补装缺少的依赖。建议使用 Python 3.12，后台任务使用了 Python 3.11 引入的 `asyncio.timeout`。

## 测试与评测

| 检查项 | 执行目录 | 命令 |
| --- | --- | --- |
| 后端单元与回归测试 | `backend/`，激活虚拟环境 | 首次执行 `python -m pip install pytest`，然后运行 `python -m pytest -q tests` |
| 任务断线恢复 | `frontend/` | `node --test tests/jobStream.test.mjs` |
| 类型检查与生产构建 | `frontend/` | `npm run build` |
| 追踪、修订与重检 | `backend/`，两端依赖已安装 | `python tests/trace_http.py`，使用临时数据库、模拟模型和真实 HTTP 请求 |

本地验证使用 Windows、Python 3.12.3、Node.js 20.18.0 和 npm 10.8.2。在独立目录按上述步骤安装后，后端 **95 项通过**（1 条 Pydantic 配置弃用警告），前端 **4 项通过**，生产构建成功，联调输出 `TRACE_HTTP_OK`。一键启动后 SQLite 自动建表，`/health` 和 `/v2` 均返回 HTTP 200。

上述验证未调用付费模型。以下是指标定义和计算示例，本次未对真实模型运行离线评分。

| 指标 | 分子 | 分母 |
| --- | --- | --- |
| 在线检查完成率 | 所有适用文档均已得出明确判定的需求数 | 有适用文档的已确认需求数 |
| 在线需求覆盖率 | 已完整覆盖的需求数 | 已完成检查的适用需求数 |
| 离线单包覆盖率 | 最终判定为 `covered` 的需求数 | 冻结清单中的需求数 |

例如 10 条已确认的适用需求中，只有 6 条完成检查，5 条完整覆盖。完成率是 6/10，在线覆盖率是 5/6。没有完成项时覆盖率为空。忽略问题只记录理由，不提高得分。

[离线评测集](evals/README.md) 包含审批流、内容社区、AI 助手和文案助手四个案例，共 52 条需求。评审模型独立读取导出的三份文档，程序再核验引用。任一适用文档缺少可定位证据，原判 `covered` 会降为 `partial`。生成阶段的自评不参与计分。详见[评分规则](evals/rubric/coverage-v1.md)、[评测命令](backend/evaluation/README.md)和[证据校验测试](backend/tests/test_evaluation_coverage.py)。

## 当前局限与后续计划

- 后台执行和事件队列依赖单个服务进程。进程重启会将未完成任务标为失败。若需要多实例部署，优先考虑任务租约和可重放事件。
- 关键词选段会漏掉分散在不同章节的同义表达。能定位原文也不能证明引用足以支持结论。后续可用人工标注的遗漏、反例和同义改写分别测量误报与漏报。
- 同一句话出现多次时，目前按首次出现的位置生成预览。下一步可增加章节路径和前后文校验，位置不唯一时让用户选择。
- 四个案例只覆盖有限业务场景。扩充案例时需要固定输入、验收清单和模型配置，单独记录评测失败项。

## 项目来源与二次开发

HarnessPRD 是我开发的需求澄清与文档生成项目。早期版本保存在 `ai-moonlight/harnessprd`，本仓库从当前版本的公开快照开始记录提交。基础版本已支持表单、多轮对话、流式生成 PRD、接口文档和开发提示词，以及整篇优化，旧版入口保留在 `/`。

以原仓库 `v2up` 分支的 `c56a16b` 为对照，该版本已经包含 `/v2` 工作台、后台任务、文档评审、基线校验、Skill 加载和离线评测框架。我在此基础上完成的主要改动可从以下入口核对。

- [需求追踪](backend/services/trace/requirements.py)和[矩阵界面](frontend/src/components/trace/TracePanel.tsx)将已确认的需求关联到三类交付物。
- [一致性评审](backend/services/trace/reviewer.py)与[修订预览](backend/services/trace/revision.py)核验原文和版本，支持按问题修订与重检。
- [任务恢复](frontend/src/hooks/useGenerationJob.ts)、[评审结果解析](backend/services/review_result_utils.py)和[可靠性回归测试](backend/tests/test_reliability.py)覆盖断线、异常输出与并发等情况。

项目使用 AI 编程工具辅助实现、测试和文档整理。

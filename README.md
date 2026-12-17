# HarnessPRD

HarnessPRD 是我用 **FastAPI、LangChain 和 React** 独立设计和开发的多 Agent 需求澄清与研发文档生成平台。它把表单和多轮对话整理成产品需求文档（PRD），再根据用户确认的版本生成接口文档和开发提示词。

**产品经理确认了一条规则，开发拿到的三份文档里，这条规则还一致吗？** 我用需求追踪矩阵把每条已确认的需求关联到具体文档版本和原文位置。跨文档一致性检查发现冲突后，用户可以对照证据，只修订有问题的片段，再检查新版本。

[运行演示](#运行演示) · [多 Agent 协作](#协作流程) · [系统架构](#系统架构) · [快速开始](#本地运行) · [测试与评测](#测试与评测)

## 运行演示

### 谁可以导出报表？

用户要求只有管理员可以导出最近三个月的报表，文件格式为 CSV。三份文档对时间和格式的描述一致，权限却出现了分歧。

打开 **需求追踪与一致性检查 → 追踪矩阵**，展开 `REQ-001` 的证据。PRD 和开发提示词第 4 行都写着“仅管理员可导出”，接口文档第 4 行却允许普通用户导出。矩阵把冲突定位到了接口文档这一列。

![追踪矩阵中，导出权限存在冲突，时间范围和文件格式均已覆盖](docs/images/trace-matrix.png)

| 1. 对照原文 | 2. 预览修订 |
| --- | --- |
| 在「一致性问题」中查看冲突双方的版本和行号，选择「定向修订 API 文档」。 | 确认最终规则后，核对逐行差异。点击「确认应用并刷新」才会写入新版本。 |
| [![一致性问题中的权限冲突及原文定位](docs/images/consistency.png)](docs/images/consistency.png) | [![接口文档的局部修订预览](docs/images/revision.png)](docs/images/revision.png) |

以上截图来自本地运行的 React 和 FastAPI。为便于复现，演示使用临时数据库、[模拟评审模型](backend/tests/test_trace.py)和固定的修订文本。图中的覆盖率、耗时和 Token 数仅描述这次演示。

<details>
<summary>查看需求录入工作台与 PRD 版本管理</summary>

从零开始时，可以填写目标用户、业务场景和功能约束，再进行多轮澄清。下图载入了[内部审批流案例](evals/cases/approval-001/v1/input.json)。

![工作台载入内部审批流的结构化表单](docs/images/workbench.png)

已有 PRD 时，可以直接导入、审阅和保存版本。下图使用仓库内的[文案助手 PRD 示例](skills/prd-generator/references/examples/friend-circle-copywriter.output.md)。

![导入的 PRD、版本历史和基线确认入口](docs/images/prd-review.png)

</details>

## 协作流程

我把模型调用拆成澄清、起草、评审和改写几个步骤。Python 代码决定何时进入下一步，用户负责确认需求、PRD 基线和最终修订。各角色可以共用同一个模型。

| 阶段 | 输入与输出 | 谁决定下一步 |
| --- | --- | --- |
| [需求澄清](backend/services/conversation_service.py) | 结构化表单提供初始摘要。模型结合多轮对话补齐需求，前端展示回填前后的差异。 | 用户确认摘要变更。 |
| [PRD 起草](backend/services/document_service.py) | Writer 读取摘要、补充对话、写作规则和模板，流式输出初稿。 | 初稿完成后自动进入评审。 |
| [PRD 评审](backend/services/prd_review_agent.py) | Reviewer 对照需求给出结构化结论、风险等级和修改意见。 | [解析器](backend/services/review_result_utils.py)校验结果。只要存在高风险问题，就会进入改写。 |
| [按需改写](backend/services/document_service.py) | 评审未通过时，Rewriter 根据初稿和意见改写一次。 | 改写后由用户审阅并确认基线，流程不再自动复审。 |
| 下游文档 | 基于确认的 PRD 生成接口文档和开发提示词，再分别执行[接口评审](backend/services/api_docs_review_agent.py)和[提示词评审](backend/services/prompts_review_agent.py)。 | 用户可以跳过接口文档，也可以根据评审意见继续优化。 |

我把“文档没通过评审”和“评审本身执行失败”分开处理。如果模型返回的评审结果无法解析，系统会先尝试修复 JSON，修复失败再重新评审。仍然失败就保留草稿并报告错误，避免把无效结论当成通过。

用户可以从摘要、澄清记录、PRD 基线或导入的 PRD 中提取[需求清单](backend/services/trace/requirements.py)。每条需求有独立的编号、修订号和适用文档。只有确认过的条目进入矩阵，编辑后需要重新确认。

## 系统架构

```mermaid
flowchart TD
    UI["React + TypeScript 工作台"] <-->|HTTP 请求与 SSE 事件| API["FastAPI + Pydantic"]
    API --> Chat["需求澄清与摘要回填"]
    API --> Jobs["asyncio 后台任务"]
    API --> Patch["修订预览与版本校验"]
    Jobs --> Gen["文档起草、评审与改写"]
    Jobs --> Trace["需求追踪与一致性检查"]
    Chat --> LLM["LangChain 模型客户端"]
    Gen --> LLM
    Trace --> LLM
    Patch --> LLM
    Jobs --> DB[("SQLite 任务与版本")]
    Patch --> DB
```

前端使用 React 18、TypeScript、Vite 和 Tailwind CSS。[工作台](frontend/src/AppV2.tsx)管理方案与文档阶段，[追踪面板](frontend/src/components/trace/TracePanel.tsx)负责需求确认、证据定位和差异预览。后端通过 [LangChain](backend/services/llm_factory.py) 接入 Anthropic 和 OpenAI 兼容服务，用 [SQLite](backend/db/database.py) 保存状态。

### 如何判断模型给出的证据可信？

我把检查分为三步，避免把检索范围有限误判成文档遗漏。

1. **规则比对**。[规则代码](backend/services/trace/evidence.py)提取可明确比较的约束，例如导出权限、时间范围、文件格式和 HTTP 方法。两个已确认需求互相矛盾时，先请用户裁决。
2. **模型评审**。[评审模块](backend/services/trace/reviewer.py)按需求选取相关章节并分批发送。若模型只看过部分章节就判定“遗漏”，系统会先记为“证据不足”，再尝试扩大检查范围。
3. **核验引文**。模型返回的引文必须同时出现在本次输入和对应版本的原文中。校验通过后，系统记录版本、行号与字符范围，供用户回到原文复核。

### 如何避免用旧结论覆盖新版本？

假设 API 文档基于 PRD v2 生成，用户随后把 PRD 改到了 v3。系统通过 [`derived_from` 版本依赖](backend/services/delivery_guards.py)识别受影响的文档，在页面和导出的 `manifest.json` 中提示复核。

- **检查时**，[检查快照](backend/services/trace/runs.py)记录文档版本、正文哈希、需求修订号、摘要、基线和评审配置。来源在检查期间发生变化，结果会标为过期。增量检查可以复用仍有效的结论，完整重检会跳过复用。
- **写入时**，[修订服务](backend/services/trace/revision.py)在事务内再次核对快照和待替换的原文。预览后若文档被修改，接口返回 HTTP 409，用户需重新生成预览。

### 浏览器断线，生成任务怎么办？

[后台任务](backend/services/job_runner.py)独立于浏览器连接运行。同一方案同时只允许一个排队中或执行中的任务。重复提交时，接口返回 HTTP 409 和已有任务编号。

[前端](frontend/src/utils/jobStream.ts)断线后先查询任务状态，必要时最多重连三次。[SSE 接口](backend/api/jobs.py)先发当前草稿快照，再发增量。前端用快照替换已显示的内容，避免重复拼接，也无需重新请求模型生成。

<details>
<summary>查看 Skill 配置、Token 预算和导出文件</summary>

- [任务配置](config/skills.yaml)把生成、优化任务绑定到不同的 Skill。[加载器](backend/services/skill_loader.py)按优先级装配说明、模板、规则和示例。
- [输入预算](backend/services/token_estimator.py)结合步骤上限和模型剩余上下文估算可用空间。默认超限告警，可通过 `TOKEN_BUDGET_MODE=reject` 开启拦截。[运行摘要](backend/services/llm_metrics.py)记录各阶段调用次数、耗时和服务商返回的 Token 用量。
- [导出 ZIP](backend/services/delivery_export_service.py)包含已生成的文档与 `manifest.json`。[追踪结果](backend/services/trace/export.py)包括 `Requirements.md`、`Traceability-Matrix.md`、`Consistency-Report.md` 和 `traceability.json`。

</details>

## 本地运行

推荐使用 Python 3.12、Node.js 20 和 npm。首次安装需要联网下载依赖。下面的命令在 Windows PowerShell 中执行。

```powershell
git clone https://github.com/wang299233/AI-.git
Set-Location .\AI-
if (!(Test-Path .\backend\.env)) {
    Copy-Item .\backend\.env.example .\backend\.env
}
py -3.12 run_local.py
```

若没有 `py` 启动器，且 `python` 指向 Python 3.12，可使用 `python run_local.py`。[启动脚本](run_local.py)会检查并补装依赖、按需创建虚拟环境，随后启动前后端。首次启动自动创建 `backend/data/sessions.db`。输入 `Q` 并回车可关闭服务。

[进入工作台](http://localhost:5173/v2) · [我的方案](http://localhost:5173/v2/list) · [健康检查](http://localhost:8000/health) · [API 文档](http://localhost:8000/docs)

**无需密钥体验界面**。选择「我有 PRD」，粘贴[示例文档](skills/prd-generator/references/examples/friend-circle-copywriter.output.md)的 Markdown 原文，点击「进入 PRD 环节」，即可查看正文、版本历史与基线确认。下方的自动化测试也能在无密钥环境中验证追踪和修订流程。

**使用真实模型**。参考[配置示例](backend/.env.example)编辑 `backend/.env`，选择一种服务，将 `DEFAULT_LLM_MODEL` 设为账号可用的模型名，然后重启后端。澄清、生成、检查和修订会把相关内容发送给所选模型服务，可能产生费用。

| 服务 | `DEFAULT_LLM_PROVIDER` | 凭据与地址 |
| --- | --- | --- |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY`，可选 `ANTHROPIC_BASE_URL` |
| OpenAI 或兼容服务 | `openai` | `OPENAI_API_KEY`，自定义服务填写 `OPENAI_BASE_URL` |

<details>
<summary>手动安装并分别启动前后端</summary>

从仓库根目录打开两个终端。Windows 用户先按上面的步骤创建 `backend/.env`。

**后端 · Windows PowerShell**

```powershell
Set-Location .\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```

**后端 · macOS / Linux**

```bash
cd backend
test -f .env || cp .env.example .env
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn main:app --reload --port 8000
```

**前端 · 第二个终端**

```bash
cd frontend
npm ci
npm run dev
```

</details>

## 测试与评测

### 工程验证

在 Windows、Python 3.12.3、Node.js 20.18.0 和 npm 10.8.2 环境下验证。以下命令从仓库根目录执行，使用已安装的前后端依赖，无需付费模型。

| 检查项 | 最近一次本地结果 | 主要验证内容 |
| --- | --- | --- |
| 后端测试 | 95 项通过，1 条 Pydantic 弃用警告 | [评审解析、并发任务与基线校验](backend/tests/test_reliability.py)，[证据验证与版本变化](backend/tests/test_trace.py) |
| [前端事件流测试](frontend/tests/jobStream.test.mjs) | 4 项通过 | 快照替换、完成事件丢失、失败处理和重连上限 |
| [HTTP / SSE 联调](backend/tests/trace_http.py) | `TRACE_HTTP_OK` | 临时数据库和模拟模型下，实际请求接口验证冲突、修订、过期与重检 |
| 前端生产构建 | 通过 | TypeScript 类型检查与 Vite 打包 |

```powershell
Push-Location .\backend
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe tests/trace_http.py
Pop-Location

Push-Location .\frontend
node --test tests/jobStream.test.mjs
npm run build
Pop-Location
```

### 如何衡量生成质量？

工作台同时显示**检查完成率**和**需求覆盖率**。假设 10 条适用需求中有 6 条完成检查，其中 5 条完整覆盖，完成率是 6/10，覆盖率是 5/6。其余 4 条仍需核对。没有完成项时，覆盖率留空。这个例子只说明计算方法。

我还整理了[四组固定案例](evals/README.md)，覆盖内部审批流、内容社区、AI 助手和文案助手，共 **52 条验收需求**。生成阶段使用固定表单，评测阶段才向评审模型提供验收清单，生成过程中的自评不参与计分。

以审批流的 [`APPR-R03`](evals/cases/approval-001/v1/requirements.json) 为例，驳回时必须填写理由，任一节点驳回后整单应进入已驳回状态。评审需要在 PRD、接口文档和开发提示词中分别找到依据。任何一份适用文档缺少可定位的引文，程序都会将模型给出的 `covered` 降为 `partial`。

单包覆盖率按最终完整覆盖的需求数除以该案例的全部验收需求数计算。当前公开的结果仅包含工程验证，尚未报告真实模型的离线覆盖率。

[复现审批流案例](evals/cases/approval-001/v1/PLATFORM_FILL.md) · [评分规则](evals/rubric/coverage-v1.md) · [评测命令](backend/evaluation/README.md) · [引文校验测试](backend/tests/test_evaluation_coverage.py)

## 当前局限

- **服务重启**。后台执行和实时事件依赖单个进程。浏览器断线后可以重连，服务进程重启则会将未完成任务标为失败。
- **证据质量**。关键词选段可能漏掉同义表达。找到原文只能证明引文存在，仍需人工核对它是否足以支持结论。
- **重复文本**。同一句话出现多次时，当前实现使用首次匹配的位置。应用修订前应核对章节和上下文。

---

**作者**　[wang299233](https://github.com/wang299233) · 我独立完成了前后端开发、Agent 编排、需求追踪、版本管理与评测体系设计，并使用 AI 编程工具辅助实现、测试和文档整理。

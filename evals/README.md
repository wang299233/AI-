# HarnessPRD 评测数据

每个案例包含固定输入 `input.json`、验收清单 `requirements.json`、案例信息和采集说明。生成时只使用表单输入。导出三份文档后，离线评审模型才会看到验收清单。

| 案例 | 需求数 | 前端回填入口 | 采集说明 |
| --- | ---: | --- | --- |
| approval-001 | 12 | 评测·审批流 | [v1](cases/approval-001/v1/PLATFORM_FILL.md) |
| community-001 | 12 | 评测·内容社区 | [v1](cases/community-001/v1/PLATFORM_FILL.md) |
| copilot-001 | 12 | 评测·AI助手 | [v1](cases/copilot-001/v1/PLATFORM_FILL.md) |
| copywriter-001 | 16 | 评测·文案助手 | [v1](cases/copywriter-001/v1/PLATFORM_FILL.md) |

[前端冻结数据](../frontend/src/evals/frozenCases.ts) 应与对应版本的 `input.json` 中的 `form` 一致。若业务规则发生变化，保留旧版本并增加新版本。

## 采集与评分

1. 按上表的说明回填案例，不追加新规则，依次生成 PRD、接口文档和开发提示词。
2. 导出并解压到 `artifacts/<collection>/<case>/<attempt>/`。三份文档必须直接放在尝试目录下。检查交付包中的版本告警。
3. 按[评测命令](../backend/evaluation/README.md)依次检查文件、评分和汇总。每次明确指定案例编号和尝试编号，避免使用默认的文案助手清单。
4. 在 `reviews/<attempt>.auto.json` 中核对每条结论、引用和错误。批次报告保存在 `reports/`，可选用 LangSmith 记录实验。

单包按[评分规则](rubric/coverage-v1.md)统计完整覆盖的需求占比。批次对有数值的交付包等权平均，带有 `needs_review` 标记的结果也可能计入。比较版本时同时查看评审状态和错误明细。

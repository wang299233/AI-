# copywriter-001 / v1 平台采集

1. 在 `/v2` 新建方案，选择“评测冻结”下的 **评测·文案助手**，确认页面显示 `copywriter-001/v1`。行业模板的输入可能不同。
2. 对照 [input.json](input.json) 的 `form` 检查回填结果。开始澄清后不追加新规则，直接生成 PRD。不要把评分用的需求清单提供给生成模型。
3. 确认 PRD 基线，再生成接口文档和开发提示词，导出 ZIP。检查 `manifest.json` 中的 `stale_warnings`，有版本落后时先核对来源。
4. 将三份 Markdown 解压到 `evals/artifacts/smoke-001/copywriter-001/copywriter-001-r1-a01/`。不同轮次使用不同的目录名和尝试编号。
5. 在 `backend/` 激活虚拟环境后执行以下命令。第二条命令会调用评审模型。

```bash
python -m evaluation check --case-id copywriter-001 --attempt-id copywriter-001-r1-a01
python -m evaluation judge --case-id copywriter-001 --attempt-id copywriter-001-r1-a01
```

需要改变输入时另建案例版本，保留原始回填数据。详见[评测流程](../../../README.md)。

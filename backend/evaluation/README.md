# 离线需求覆盖率评测

命令从 `backend/` 执行。激活项目虚拟环境并按[本地运行说明](../../README.md#本地运行)安装依赖。判断生成质量需要配置模型，检查文件和汇总本地报告无需模型调用。

## 准备一份交付包

按[审批流采集步骤](../../evals/cases/approval-001/v1/PLATFORM_FILL.md)生成并导出文档。下面的目录从仓库根目录算起。

```text
evals/artifacts/smoke-001/approval-001/approval-001-r1-a01/
  PRD.md
  API-Docs.md
  Prompts.md
  run-record.json    # 可选
```

[加载器](artifact_loader.py)按尝试编号查找目录，也可以从 `run-record.json` 的 `attempt_id` 查找。可选记录示例如下。

```json
{"attempt_id":"approval-001-r1-a01","round":1,"package_consistent":true}
```

`package_consistent` 缺省为真。加载器不会据此核对交付清单中的版本，请自行检查 `manifest.json` 的 `stale_warnings`。显式设为假时，评测拒绝给该包打分。

## 检查、评分和汇总

```bash
python -m evaluation check --case-id approval-001 --attempt-id approval-001-r1-a01
python -m evaluation judge --case-id approval-001 --attempt-id approval-001-r1-a01
python -m evaluation report --collection-id smoke-001 --attempt-id approval-001-r1-a01
```

- `check` 显示清单长度、文档字符数和内容哈希。确认案例与目录匹配，省略 `--case-id` 时默认读取 `copywriter-001`。
- `judge` 逐条调用模型，写入 `evals/reviews/<attempt>.auto.json`。再次使用同一编号会写到同一文件。
- `report` 读取本地评分文件并写入 `evals/reports/`。多包汇总时重复传入 `--attempt-id`。省略该选项会读取全部本地自动评分文件，`--collection-id` 只标识报告批次。

## 如何复核结果

[评审逻辑](judge.py)按关键词和别名选择长文档章节。[引用匹配](coverage.py)会忽略部分标点和空白差异，尝试恢复短片段。纠正错标文档时关闭关键词匹配。任一适用文档缺少可定位的证据，模型原判 `covered` 会降为 `partial`。计分以最终状态为准。

先看 `review_status` 和 `errors`。个别模型调用失败时，该条可能暂记为 `missing`，需要区分评测错误和真实遗漏。报告按有数值的包等权平均，包含仍需复核但有分数的包。详情见[评分规则](../../evals/rubric/coverage-v1.md)。

## 可选的 LangSmith 实验

安装 `python -m pip install -r evaluation/requirements-eval.txt` 并配置 `LANGSMITH_API_KEY`。以下两种方式都会向外部服务写入数据，包括案例信息和验收清单。[样本更新逻辑](langsmith_runner.py)会先删除同编号、同版本的旧样本。只在允许上传且确认可以替换样本的环境下使用。

```bash
# 通过 LangSmith 执行评审
python -m evaluation judge --case-id approval-001 --attempt-id approval-001-r1-a01 --via-langsmith

# 只发布本地已有结果
python -m evaluation publish --case-id approval-001 --attempt-id approval-001-r1-a01
```

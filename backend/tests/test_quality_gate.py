"""检查文档结构和功能对应关系。"""

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.quality_gate import run_quality_gate  # noqa: E402

REPO_ROOT = BACKEND_DIR.parent
SAMPLE_PRD = (
    REPO_ROOT
    / "skills/prd-generator/references/examples/friend-circle-copywriter.output.md"
).read_text(encoding="utf-8")


def test_prd_sample_passes():
    result = run_quality_gate("prd", SAMPLE_PRD)
    assert result["doc_type"] == "prd"
    assert result["score"] >= 80
    assert result["passed"] is True


def test_prd_missing_scope_fails():
    broken = SAMPLE_PRD.replace("## 6. 项目范围", "## 6. 备注")
    result = run_quality_gate("prd", broken)
    assert result["passed"] is False
    assert any(c["id"] == "prd.section.scope" and not c["passed"] for c in result["checks"])


def test_empty_content():
    result = run_quality_gate("prd", "")
    assert result["passed"] is False
    assert result["checks"][0]["id"] == "empty_content"


def test_api_docs_minimal():
    content = """
## 核心接口
### POST /api/v1/tasks
{"code": 0, "data": {}}
## 边缘接口
### GET /api/v1/health
"""
    result = run_quality_gate("api-docs", content)
    assert result["doc_type"] == "api-docs"
    assert any(c["id"] == "api.section.core" and c["passed"] for c in result["checks"])


def test_api_docs_missing_core():
    content = '{"code": 0, "data": {}} /api/v1/x'
    result = run_quality_gate("api-docs", content)
    assert any(c["id"] == "api.section.core" and not c["passed"] for c in result["checks"])


def test_api_docs_skill_template_format():
    """skill 示例格式：### 标题 + **方法** / **路径** 分行"""
    content = """
## 核心接口

### 1. 创建申请

- **方法**：POST
- **路径**：`/api/v1/applications`
- **功能**：发起人选择模板并填写表单。

**请求参数**

| 参数名 | 类型 | 必填 | 说明 |
| template_id | string | 是 | 模板 ID |

**响应示例**

```json
{"code": 0, "message": "ok", "data": {"id": "app_001"}}
```

## 边缘接口

### 健康检查

- **方法**：GET
- **路径**：`/api/v1/health`
"""
    result = run_quality_gate("api-docs", content)
    endpoint_check = next(c for c in result["checks"] if c["id"] == "api.endpoint.count")
    assert endpoint_check["passed"] is True
    assert result["score"] == 100


def test_prompts_sections():
    content = """
## 1. 项目总览提示词
## 2. 功能开发提示词
### 邮箱注册
实现邮箱注册与登录。
## 3. 接口实现提示词
## 4. 前端开发提示词
## 5. 代码审查提示词
"""
    prd = """
## 2. 功能需求
### MVP 功能（v1）
| 功能名称 | 功能描述 | 用户价值 |
|---------|---------|---------|
| 邮箱注册 | 仅邮箱 | 身份 |
"""
    result = run_quality_gate(
        "prompts",
        content,
        {"prd_content": prd, "api_docs_content": "x"},
    )
    assert result["doc_type"] == "prompts"
    assert any(c["id"] == "prompts.section.context" and c["passed"] for c in result["checks"])
    cov = next(c for c in result["checks"] if c["id"] == "prompts.feature.mvp_coverage")
    assert cov["passed"] is True


def test_prompts_mvp_coverage_allows_split_and_catches_missing():
    prd = """
### MVP 功能（v1）
| 功能名称 | 功能描述 | 用户价值 |
|---------|---------|---------|
| 邮箱注册 | 仅邮箱 | 身份 |
| 图文发帖 | 最多9图 | UGC |
"""
    # 细分功能可以拆成多条提示词，只要所有 MVP 名称都能匹配。
    ok = """
## 1. 项目总览提示词
## 2. 功能开发提示词
### 邮箱注册-前端
邮箱注册表单
### 邮箱注册-后端
邮箱注册接口
### 图文发帖
发帖与图片校验
## 3. 接口实现提示词
## 4. 前端开发提示词
## 5. 代码审查提示词
"""
    result_ok = run_quality_gate("prompts", ok, {"prd_content": prd, "api_docs_content": "x"})
    cov_ok = next(c for c in result_ok["checks"] if c["id"] == "prompts.feature.mvp_coverage")
    assert cov_ok["passed"] is True
    assert result_ok["passed"] is True

    # 章节齐全仍可能漏掉具体功能，这里故意缺少“图文发帖”。
    bad = """
## 1. 项目总览提示词
## 2. 功能开发提示词
### 邮箱注册
仅邮箱
## 3. 接口实现提示词
## 4. 前端开发提示词
## 5. 代码审查提示词
"""
    result_bad = run_quality_gate("prompts", bad, {"prd_content": prd, "api_docs_content": "x"})
    cov_bad = next(c for c in result_bad["checks"] if c["id"] == "prompts.feature.mvp_coverage")
    assert cov_bad["passed"] is False
    assert "图文发帖" in (cov_bad.get("detail") or "")
    assert result_bad["passed"] is False

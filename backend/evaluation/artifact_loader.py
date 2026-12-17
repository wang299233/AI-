from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evaluation.paths import case_dir, resolve_artifact_dir

DOC_FILES = {
    "prd": "PRD.md",
    "api-docs": "API-Docs.md",
    "prompts": "Prompts.md",
}


@dataclass
class CaseBundle:
    case_id: str
    case_version: str
    input_data: dict[str, Any]
    requirements: dict[str, Any]
    case_manifest: dict[str, Any]
    input_path: Path
    requirements_path: Path


@dataclass
class ArtifactBundle:
    attempt_id: str
    artifact_dir: Path
    run_record: dict[str, Any]
    documents: dict[str, str]
    artifact_hash: str
    package_consistent: bool


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_case(case_id: str, case_version: str = "v1") -> CaseBundle:
    root = case_dir(case_id, case_version)
    input_path = root / "input.json"
    requirements_path = root / "requirements.json"
    manifest_path = root / "case-manifest.json"
    if not input_path.exists() or not requirements_path.exists():
        raise FileNotFoundError(f"案例不完整: {root}")
    manifest = _read_json(manifest_path) if manifest_path.exists() else {}
    return CaseBundle(
        case_id=case_id,
        case_version=case_version,
        input_data=_read_json(input_path),
        requirements=_read_json(requirements_path),
        case_manifest=manifest,
        input_path=input_path,
        requirements_path=requirements_path,
    )


def _hash_texts(parts: dict[str, str]) -> str:
    h = hashlib.sha256()
    for key in sorted(parts.keys()):
        h.update(key.encode("utf-8"))
        h.update(b"\0")
        h.update(parts[key].encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def load_artifact(
    artifact_dir: str | Path,
    attempt_id: str | None = None,
) -> ArtifactBundle:
    root = resolve_artifact_dir(artifact_dir)
    if not root.exists():
        raise FileNotFoundError(f"产物目录不存在: {root}")

    run_record_path = root / "run-record.json"
    run_record = _read_json(run_record_path) if run_record_path.exists() else {}
    resolved_attempt = attempt_id or run_record.get("attempt_id") or root.name

    documents: dict[str, str] = {}
    missing: list[str] = []
    for doc_id, filename in DOC_FILES.items():
        path = root / filename
        if not path.exists():
            missing.append(filename)
            continue
        documents[doc_id] = path.read_text(encoding="utf-8")

    if missing:
        raise FileNotFoundError(f"缺少文档 {missing} @ {root}")

    package_consistent = bool(run_record.get("package_consistent", True))
    return ArtifactBundle(
        attempt_id=resolved_attempt,
        artifact_dir=root,
        run_record=run_record,
        documents=documents,
        artifact_hash=_hash_texts(documents),
        package_consistent=package_consistent,
    )


def find_artifact_by_attempt(attempt_id: str) -> Path:
    """在 evals/artifacts 下按 attempt_id 目录名或 run-record 查找。"""
    from evaluation.paths import ARTIFACTS_ROOT

    if not ARTIFACTS_ROOT.exists():
        raise FileNotFoundError(ARTIFACTS_ROOT)

    direct = list(ARTIFACTS_ROOT.rglob(attempt_id))
    for path in direct:
        if path.is_dir() and (path / "PRD.md").exists():
            return path

    for run_record in ARTIFACTS_ROOT.rglob("run-record.json"):
        data = _read_json(run_record)
        if data.get("attempt_id") == attempt_id:
            return run_record.parent

    raise FileNotFoundError(f"未找到 attempt_id={attempt_id} 的产物")

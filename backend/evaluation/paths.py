from __future__ import annotations

from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
EVALS_ROOT = REPO_ROOT / "evals"
CASES_ROOT = EVALS_ROOT / "cases"
ARTIFACTS_ROOT = EVALS_ROOT / "artifacts"
REVIEWS_ROOT = EVALS_ROOT / "reviews"
REPORTS_ROOT = EVALS_ROOT / "reports"
UPLOAD_MAP_ROOT = EVALS_ROOT / "uploads"


def case_dir(case_id: str, case_version: str = "v1") -> Path:
    return CASES_ROOT / case_id / case_version


def resolve_artifact_dir(artifact_dir: str | Path) -> Path:
    path = Path(artifact_dir)
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path.resolve()

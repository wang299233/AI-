from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from dotenv import load_dotenv

load_dotenv(BACKEND_ROOT / ".env", override=True)

from evaluation.artifact_loader import (  # noqa: E402
    find_artifact_by_attempt,
    load_artifact,
    load_case,
)
from evaluation.judge import run_llm_judge, save_review  # noqa: E402
from evaluation.langsmith_runner import (  # noqa: E402
    publish_review_experiment,
    run_judge_via_langsmith_evaluate,
)
from evaluation.paths import REVIEWS_ROOT  # noqa: E402
from evaluation.report import build_coverage_report, write_report  # noqa: E402


def _cmd_check(args: argparse.Namespace) -> int:
    case = load_case(args.case_id, args.case_version)
    artifact_dir = args.artifact_dir or find_artifact_by_attempt(args.attempt_id)
    artifact = load_artifact(artifact_dir, attempt_id=args.attempt_id)
    reqs = case.requirements.get("requirements") or []
    print(
        json.dumps(
            {
                "case_id": case.case_id,
                "case_version": case.case_version,
                "requirement_count": len(reqs),
                "attempt_id": artifact.attempt_id,
                "artifact_dir": str(artifact.artifact_dir),
                "artifact_hash": artifact.artifact_hash[:16] + "…",
                "docs": {k: len(v) for k, v in artifact.documents.items()},
                "package_consistent": artifact.package_consistent,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_judge(args: argparse.Namespace) -> int:
    case = load_case(args.case_id, args.case_version)
    artifact_dir = args.artifact_dir or find_artifact_by_attempt(args.attempt_id)
    artifact = load_artifact(artifact_dir, attempt_id=args.attempt_id)

    if args.via_langsmith:
        review, mapping = run_judge_via_langsmith_evaluate(
            case,
            artifact,
            judge_fn=run_llm_judge,
            experiment_prefix=args.experiment_prefix,
        )
        out = REVIEWS_ROOT / f"{artifact.attempt_id}.auto.json"
        save_review(review, out)
        print(json.dumps({"review_path": str(out), "summary": review.summary.model_dump() if review.summary else None, "review_status": review.review_status, "langsmith": mapping, "errors": review.errors[:10]}, ensure_ascii=False, indent=2))
        return 0 if review.review_status in {"completed", "needs_review"} else 1

    review = run_llm_judge(case, artifact)
    out = REVIEWS_ROOT / f"{artifact.attempt_id}.auto.json"
    save_review(review, out)
    print(
        json.dumps(
            {
                "review_path": str(out),
                "review_status": review.review_status,
                "summary": review.summary.model_dump() if review.summary else None,
                "error_count": len(review.errors),
                "errors_preview": review.errors[:8],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if review.review_status in {"completed", "needs_review"} else 1


def _cmd_publish(args: argparse.Namespace) -> int:
    case = load_case(args.case_id, args.case_version)
    artifact_dir = args.artifact_dir or find_artifact_by_attempt(args.attempt_id)
    artifact = load_artifact(artifact_dir, attempt_id=args.attempt_id)
    review_path = Path(args.review) if args.review else REVIEWS_ROOT / f"{artifact.attempt_id}.auto.json"
    if not review_path.exists():
        raise FileNotFoundError(f"找不到评审文件: {review_path}（请先 judge）")
    from evaluation.schemas import ReviewResult

    review = ReviewResult.model_validate(json.loads(review_path.read_text(encoding="utf-8")))
    mapping = publish_review_experiment(
        case,
        artifact,
        review,
        experiment_prefix=args.experiment_prefix,
    )
    print(json.dumps(mapping, ensure_ascii=False, indent=2))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    attempt_ids = args.attempt_id or None
    report = build_coverage_report(
        attempt_ids=attempt_ids,
        collection_id=args.collection_id,
    )
    stem = args.stem or f"{args.collection_id}-coverage-latest"
    json_path, md_path = write_report(report, stem=stem)
    print(
        json.dumps(
            {
                "report_id": report["report_id"],
                "mean_coverage_display": report["metrics"]["mean_coverage_display"],
                "package_count": report["batch"]["attempt_count"],
                "json_path": str(json_path),
                "markdown_path": str(md_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="harnessprd 需求交付覆盖率评测 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="检查案例与产物是否可读")
    check.add_argument("--case-id", default="copywriter-001")
    check.add_argument("--case-version", default="v1")
    check.add_argument("--attempt-id", default="copywriter-001-r1-a01")
    check.add_argument("--artifact-dir", default=None)
    check.set_defaults(func=_cmd_check)

    judge = sub.add_parser("judge", help="运行 LLM Judge（可经 LangSmith evaluate）")
    judge.add_argument("--case-id", default="copywriter-001")
    judge.add_argument("--case-version", default="v1")
    judge.add_argument("--attempt-id", default="copywriter-001-r1-a01")
    judge.add_argument("--artifact-dir", default=None)
    judge.add_argument("--via-langsmith", action="store_true", help="通过 LangSmith evaluate 跑 Judge 并上传 Feedback")
    judge.add_argument("--experiment-prefix", default=None)
    judge.set_defaults(func=_cmd_judge)

    publish = sub.add_parser("publish", help="仅上传已有本地评审（不重调 Judge）")
    publish.add_argument("--case-id", default="copywriter-001")
    publish.add_argument("--case-version", default="v1")
    publish.add_argument("--attempt-id", default="copywriter-001-r1-a01")
    publish.add_argument("--artifact-dir", default=None)
    publish.add_argument("--review", default=None, help="默认 evals/reviews/<attempt>.auto.json")
    publish.add_argument("--experiment-prefix", default=None)
    publish.set_defaults(func=_cmd_publish)

    report = sub.add_parser("report", help="从本地 *.auto.json 汇总覆盖率报告（不调模型）")
    report.add_argument("--collection-id", default="smoke-001")
    report.add_argument(
        "--attempt-id",
        action="append",
        default=None,
        help="可重复传入；默认汇总 reviews 下全部 auto",
    )
    report.add_argument("--stem", default=None, help="输出文件名（不含扩展名），默认 <collection>-coverage-latest")
    report.set_defaults(func=_cmd_report)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))

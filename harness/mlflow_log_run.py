"""Лог одного агентского прогона в MLflow.

Минимальный stub под §3.4 практ-отчёта (PromptOps via MLflow). Берёт уже
посчитанные метрики (reports/<agent>_metrics.json), JSONL прогона и лог-файл
и заливает в локальный MLflow tracking server.

Usage:
    python -m harness.mlflow_log_run \\
        --run runs/agent_v1.1_juror.jsonl \\
        --metrics reports/agent_v1.1_juror_metrics.json \\
        --agent-id agent-v1.1-juror \\
        --dataset-id main_v3 \\
        --tag wave=W17 --tag matcher=line+sim
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Optional

import mlflow

DEFAULT_TRACKING_URI = os.environ.get(
    "MLFLOW_TRACKING_URI", "sqlite:///mlflow.db"
)
DEFAULT_EXPERIMENT = "rewai-thesis-baselines"

# Метрики из reports/*_metrics.json, которые имеет смысл вытащить top-level.
SCALAR_METRICS = (
    "n_prs", "n_gt_defects", "n_agent_comments",
    "tp", "fp", "fn",
    "precision", "recall", "fpr",
    "severity_accuracy_strict", "severity_mae",
    "latency_p50_ms", "latency_p95_ms",
)


def _flatten_by_category(by_cat: dict) -> dict[str, float]:
    out: dict[str, float] = {}
    for cat, m in by_cat.items():
        prefix = f"cat_{cat}".lower()
        for k, v in m.items():
            if isinstance(v, (int, float)):
                out[f"{prefix}_{k}"] = float(v)
    return out


def log_run(
    *,
    run_jsonl: Path,
    metrics_json: Path,
    agent_id: str,
    dataset_id: str,
    log_file: Optional[Path] = None,
    extra_tags: Optional[dict[str, str]] = None,
    extra_params: Optional[dict[str, str]] = None,
    run_name: Optional[str] = None,
) -> str:
    """Создать MLflow run и залить в него артефакты+метрики. Вернуть run_id."""
    if not metrics_json.exists():
        raise FileNotFoundError(f"metrics file not found: {metrics_json}")
    metrics = json.loads(metrics_json.read_text())

    tags = {
        "agent_id": agent_id,
        "dataset_id": dataset_id,
        **(extra_tags or {}),
    }
    params = {
        "agent_id": agent_id,
        "dataset_id": dataset_id,
        **(extra_params or {}),
    }

    with mlflow.start_run(run_name=run_name or agent_id) as r:
        for k, v in tags.items():
            mlflow.set_tag(k, str(v))
        for k, v in params.items():
            mlflow.log_param(k, str(v))

        for k in SCALAR_METRICS:
            if k in metrics and isinstance(metrics[k], (int, float)):
                mlflow.log_metric(k, float(metrics[k]))

        if "by_category" in metrics:
            for k, v in _flatten_by_category(metrics["by_category"]).items():
                mlflow.log_metric(k, v)

        if run_jsonl.exists():
            mlflow.log_artifact(str(run_jsonl), artifact_path="run")
        mlflow.log_artifact(str(metrics_json), artifact_path="metrics")
        if log_file and log_file.exists():
            mlflow.log_artifact(str(log_file), artifact_path="logs")
        return r.info.run_id


def _parse_kv(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for it in items or []:
        if "=" not in it:
            raise ValueError(f"--tag/--param expects key=value, got: {it!r}")
        k, _, v = it.partition("=")
        out[k.strip()] = v.strip()
    return out


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, required=True, help="JSONL файл прогона")
    p.add_argument("--metrics", type=Path, required=True,
                   help="reports/<agent>_metrics.json")
    p.add_argument("--agent-id", required=True)
    p.add_argument("--dataset-id", default="main_v3")
    p.add_argument("--log-file", type=Path, default=None)
    p.add_argument("--tracking-uri", default=DEFAULT_TRACKING_URI)
    p.add_argument("--experiment", default=DEFAULT_EXPERIMENT)
    p.add_argument("--run-name", default=None)
    p.add_argument("--tag", action="append", default=[],
                   help="key=value (можно несколько раз)")
    p.add_argument("--param", action="append", default=[], help="key=value")
    args = p.parse_args(argv)

    mlflow.set_tracking_uri(args.tracking_uri)
    mlflow.set_experiment(args.experiment)

    rid = log_run(
        run_jsonl=args.run,
        metrics_json=args.metrics,
        agent_id=args.agent_id,
        dataset_id=args.dataset_id,
        log_file=args.log_file,
        extra_tags=_parse_kv(args.tag),
        extra_params=_parse_kv(args.param),
        run_name=args.run_name,
    )
    print(f"[mlflow] logged run {rid} (experiment={args.experiment}, agent={args.agent_id})",
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

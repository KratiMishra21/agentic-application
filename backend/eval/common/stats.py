from __future__ import annotations

import csv
from pathlib import Path
from statistics import mean, median


def _safe_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_csv_rows(path: str | Path):
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def summarize_eval_csv(path: str | Path) -> dict:
    rows = read_csv_rows(path)
    if not rows:
        return {"n_rows": 0}

    summary = {
        "n_rows": len(rows),
        "job_ids": sorted({row.get("job_id", "") for row in rows if row.get("job_id")}),
        "job_count": len({row.get("job_id", "") for row in rows if row.get("job_id")}),
        "weighted_score_mean": _mean_of(rows, "weighted_score"),
        "weighted_score_median": _median_of(rows, "weighted_score"),
        "uniform_score_mean": _mean_of(rows, "uniform_score"),
        "uniform_score_median": _median_of(rows, "uniform_score"),
        "score_delta_mean": _mean_of(rows, "score_delta"),
        "score_delta_median": _median_of(rows, "score_delta"),
        "weighted_shortlist_count": sum(1 for row in rows if str(row.get("weighted_shortlisted", "")).lower() == "true"),
        "uniform_shortlist_count": sum(1 for row in rows if str(row.get("uniform_shortlisted", "")).lower() == "true"),
        "decision_changed_by_weighting_count": sum(1 for row in rows if str(row.get("decision_changed_by_weighting", "")).lower() == "true"),
        "decision_changed_by_weighting_fraction": 0.0,
        "weighted_shortlist_rate": 0.0,
        "uniform_shortlist_rate": 0.0,
    }

    summary["decision_changed_by_weighting_fraction"] = (
        summary["decision_changed_by_weighting_count"] / summary["n_rows"] if summary["n_rows"] else 0.0
    )
    summary["weighted_shortlist_rate"] = (
        summary["weighted_shortlist_count"] / summary["n_rows"] if summary["n_rows"] else 0.0
    )
    summary["uniform_shortlist_rate"] = (
        summary["uniform_shortlist_count"] / summary["n_rows"] if summary["n_rows"] else 0.0
    )
    return summary


def _values_for(rows, key):
    values = []
    for row in rows:
        value = _safe_float(row.get(key))
        if value is not None:
            values.append(value)
    return values


def _mean_of(rows, key):
    values = _values_for(rows, key)
    return round(mean(values), 6) if values else 0.0


def _median_of(rows, key):
    values = _values_for(rows, key)
    return round(median(values), 6) if values else 0.0

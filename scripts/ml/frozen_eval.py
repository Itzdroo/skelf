"""Score the frozen evaluation set with the shipped artifact.

The frozen set is fixed on disk, so this is the one measurement that does not
move when the sample is rebuilt: the artifact is loaded as deployed and the rows
are scored as published, with no refit and no holdout split.

    python scripts/ml/frozen_eval.py
    python scripts/ml/frozen_eval.py --json

Precision at the top is the headline. An investigator reads the first handful of
wallets in the ranking, so the question that matters is how many of those are
actually scam, not how the score behaves across the whole population.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.services.ml.model import RiskModel  # noqa: E402


DEPLOYED = ROOT / "app" / "data" / "ml" / "risk_model.json"
FROZEN = ROOT / "app" / "data" / "ml" / "frozen_set.json"
FULL_HISTORY = ROOT / "app" / "data" / "ml" / "frozen_full_history.json"


def _auc(pairs: list[tuple[float, int]]) -> float:
    """ROC AUC by rank, ties averaged, no dependency on a stats package."""

    ordered = sorted(pairs, key=lambda pair: pair[0])
    ranks: dict[float, list[int]] = {}
    for index, (score, _label) in enumerate(ordered, start=1):
        ranks.setdefault(score, []).append(index)
    positive_rank_sum = 0.0
    positives = 0
    for score, label in ordered:
        if label != 1:
            continue
        positions = ranks[score]
        positive_rank_sum += sum(positions) / len(positions)
        positives += 1
    negatives = len(ordered) - positives
    if positives == 0 or negatives == 0:
        return float("nan")
    return (positive_rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def _average_precision(ranked: list[tuple[float, int]]) -> float:
    hits = 0
    total = 0.0
    for index, (_score, label) in enumerate(ranked, start=1):
        if label != 1:
            continue
        hits += 1
        total += hits / index
    positives = sum(1 for _score, label in ranked if label == 1)
    return total / positives if positives else float("nan")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=str(DEPLOYED))
    parser.add_argument("--frozen", default=str(FROZEN))
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--include-censored",
        action="store_true",
        help="score the rows whose history was cut at the page cap too, on their truncated features",
    )
    parser.add_argument(
        "--full-history",
        default=str(FULL_HISTORY),
        help="re-read scores for the censored rows; using them measures the whole set on full histories",
    )
    args = parser.parse_args()

    model = RiskModel.load(Path(args.model))
    payload = json.loads(Path(args.frozen).read_text())
    rows = payload["rows"]
    censored_rows = [row for row in rows if row.get("censored")]

    # A censored row's stored features were built on a history cut at the page
    # cap, so they understate how busy the wallet is. Where the row has been
    # re-read past the cap, that score replaces the truncated one and the whole
    # set can be measured; where it has not, the row is left out rather than
    # counted as quiet.
    reread: dict[str, float] = {}
    full_path = Path(args.full_history)
    if full_path.exists() and not args.include_censored:
        reread = {
            row["address"].lower(): float(row["score_full_history"])
            for row in json.loads(full_path.read_text())["rows"]
            if row.get("score_full_history") is not None
        }

    scored: list[tuple[float, int]] = []
    excluded = 0
    for row in rows:
        label = int(row["label"])
        full = reread.get(row["address"].lower())
        if full is not None:
            scored.append((full, label))
        elif row.get("censored") and not args.include_censored:
            excluded += 1
        else:
            scored.append((model.score(row["features"])[0], label))
    ranked = sorted(scored, key=lambda pair: -pair[0])

    report: dict[str, object] = {
        "model_version": model.version,
        "frozen_at": payload.get("frozen_at"),
        "rows": len(rows),
        "scam": sum(1 for _score, label in scored if label == 1),
        "ordinary": sum(1 for _score, label in scored if label == 0),
        "roc_auc": round(_auc(scored), 4),
        "average_precision": round(_average_precision(ranked), 4),
        "base_rate": round(sum(1 for _s, label in scored if label == 1) / len(scored), 4),
        "censored_excluded": excluded,
        "censored_total": len(censored_rows),
        "censored_on_full_history": len(reread),
    }
    for k in (1, 3, 5, 10, 25, 50):
        top = ranked[:k]
        if len(top) < k:
            continue
        hits = sum(1 for _s, label in top if label == 1)
        report[f"precision_at_{k}"] = round(hits / k, 3)
        report[f"recall_at_{k}"] = round(hits / report["scam"], 3)

    # The product's job is an order, not a threshold: an investigator reads the
    # first few rows and stops. These are the numbers in the units the tool is
    # used in - where a scam wallet actually lands - rather than whether it
    # crossed a band.
    if ranked:
        import random

        rng = random.Random(20261230)
        draws: dict[str, list[float]] = {f"{kind}_at_{k}": [] for kind in ("precision", "recall") for k in (5, 10)}
        for _ in range(1000):
            sample = [ranked[rng.randrange(len(ranked))] for _ in range(len(ranked))]
            ordered = sorted(sample, key=lambda pair: -pair[0])
            positives = sum(1 for _s, label in ordered if label == 1) or 1
            for k in (5, 10):
                hits = sum(1 for _s, label in ordered[:k] if label == 1)
                draws[f"precision_at_{k}"].append(hits / k)
                draws[f"recall_at_{k}"].append(hits / positives)
        for name, values in draws.items():
            values.sort()
            report[f"{name}_interval"] = [
                round(values[int(0.05 * len(values))], 3),
                round(values[int(0.95 * len(values)) - 1], 3),
            ]

    ranks = [index for index, (_s, label) in enumerate(ranked, start=1) if label == 1]
    if ranks:
        report["scam_median_rank"] = ranks[len(ranks) // 2]
        # A rank as a share of the list is the scale-free version: precision at a
        # fixed k depends on how long the list is, so two populations of
        # different sizes cannot be compared on it.
        report["scam_median_rank_share"] = round(100 * report["scam_median_rank"] / len(ranked), 1)
        report["scam_in_top_10"] = sum(1 for rank in ranks if rank <= 10)
        report["scam_in_top_25"] = sum(1 for rank in ranks if rank <= 25)
        report["scam_in_top_50"] = sum(1 for rank in ranks if rank <= 50)
    bands = {"high": model.high_band, "medium": model.medium_band}
    for name, cut in bands.items():
        flagged = [(score, label) for score, label in scored if score >= cut]
        report[f"{name}_band_count"] = len(flagged)
        report[f"{name}_band_scam"] = sum(1 for _s, label in flagged if label == 1)

    # False positives are the cost this model is judged on: an ordinary wallet
    # in the high band is an investigator sent after someone innocent. The card
    # quotes these two figures, so they are computed here rather than by hand.
    ordinary = [score for score, label in scored if label == 0]
    if ordinary:
        report["ordinary_count"] = len(ordinary)
        report["ordinary_mean_score"] = round(sum(ordinary) / len(ordinary), 4)
        report["ordinary_median_score"] = round(sorted(ordinary)[len(ordinary) // 2], 4)
        report["ordinary_high_band_count"] = sum(1 for s in ordinary if s >= model.high_band)
        report["ordinary_high_band_share"] = round(
            100 * report["ordinary_high_band_count"] / len(ordinary), 1
        )
    scam = [score for score, label in scored if label == 1]
    if scam:
        report["scam_high_band_share"] = round(
            100 * sum(1 for s in scam if s >= model.high_band) / len(scam), 1
        )
    # The rows left out of the headline figure are reported beside it, because a
    # rate quoted without them is the one that flatters itself.
    censored_ordinary = [
        model.score(row["features"])[0]
        for row in censored_rows
        if int(row["label"]) == 0
    ]
    if censored_ordinary:
        report["censored_ordinary_count"] = len(censored_ordinary)
        report["censored_ordinary_mean_score"] = round(
            sum(censored_ordinary) / len(censored_ordinary), 4
        )
        report["censored_ordinary_high_band_share"] = round(
            100 * sum(1 for s in censored_ordinary if s >= model.high_band) / len(censored_ordinary), 1
        )

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"shipped model {report['model_version']} on the frozen set of {report['rows']} rows "
              f"({report['scam']} scam / {report['ordinary']} ordinary, base rate {report['base_rate']})")
        for k in (5, 10, 25, 50):
            key = f"precision_at_{k}"
            if key in report:
                print(f"  precision@{k}: {report[key]}")
        print(f"  ROC AUC {report['roc_auc']}   average precision {report['average_precision']}")
        if report["censored_excluded"]:
            print(f"  ({report['censored_excluded']} of {report['censored_total']} rows excluded: not read "
                  "to the cap, which is either a wallet busier than the cap or a read the endpoint refused, "
                  "and the flag does not say which)")
        for name in bands:
            print(f"  {name} band: {report[name + '_band_count']} wallets, "
                  f"{report[name + '_band_scam']} of them scam")
        if report.get("ordinary_count"):
            print(f"  ordinary wallets: {report['ordinary_count']}, mean score "
                  f"{report['ordinary_mean_score']}, median {report['ordinary_median_score']}, "
                  f"{report['ordinary_high_band_share']}% in the high band "
                  f"({report['ordinary_high_band_count']} of {report['ordinary_count']}), "
                  f"against {report.get('scam_high_band_share')}% of scam wallets")
        if report.get("precision_at_5") is not None:
            print(f"  ranking: precision@1 {report['precision_at_1']}, @3 {report['precision_at_3']}, "
                  f"@5 {report['precision_at_5']}, @10 {report['precision_at_10']}")
            print(f"           recall@1 {report['recall_at_1']}, @3 {report['recall_at_3']}, "
                  f"@5 {report['recall_at_5']}, @10 {report['recall_at_10']}")
        if report.get("precision_at_5_interval"):
            print(f"           bootstrap 5-95%: precision@5 {report['precision_at_5_interval']}, "
                  f"recall@10 {report['recall_at_10_interval']}")
        if report.get("scam_median_rank"):
            print(f"  scam wallets: median rank {report['scam_median_rank']} of {report['rows']} "
                  f"({report['scam_median_rank_share']}% down the list), "
                  f"{report['scam_in_top_10']} in the top 10, {report['scam_in_top_25']} in the top 25, "
                  f"{report['scam_in_top_50']} in the top 50")
        if report.get("censored_on_full_history"):
            print(f"  ({report['censored_on_full_history']} censored rows scored on their full history)")
        if report.get("censored_ordinary_count") and report.get("censored_excluded"):
            print(f"  censored ordinary wallets, excluded above: "
                  f"{report['censored_ordinary_count']}, mean "
                  f"{report['censored_ordinary_mean_score']}, "
                  f"{report['censored_ordinary_high_band_share']}% in the high band")


if __name__ == "__main__":
    main()

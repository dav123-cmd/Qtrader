from .dataset import DatasetConfig
from .evaluation import THRESHOLDS, evaluate_predictions, screen, walk_forward_evaluation
from .features import FEATURE_COLUMNS
from .model_zoo import make_models
from .models import ModelVersion
from .registry import save_model, split_holdout

# One confirmatory look at the hold-out, so the bar is looser than the development bar
HOLDOUT_MIN_TRADES, HOLDOUT_MIN_AUC, HOLDOUT_MIN_T = 100, 0.51, 2.0


def _holdout_verdict(stats, key):
    s = stats["thresholds"][key]
    problems = []
    if stats["auc"] is None or stats["auc"] < HOLDOUT_MIN_AUC:
        problems.append(f"AUC {stats['auc'] if stats['auc'] is None else round(stats['auc'], 3)} < {HOLDOUT_MIN_AUC}")
    if s["trades"] < HOLDOUT_MIN_TRADES:
        problems.append(f"only {s['trades']} trades (need {HOLDOUT_MIN_TRADES})")
    if s["mean_r"] is None or s["mean_r"] <= 0:
        problems.append("net mean R is not positive")
    if s["t_stat"] is None or s["t_stat"] < HOLDOUT_MIN_T:
        problems.append(f"t-statistic below {HOLDOUT_MIN_T}")
    return problems


def train_and_validate(df, algorithm, side, config=None, folds=5, cost_r=0.05, holdout_fraction=0.2,
                       seed=42, feature_columns=None, thresholds=THRESHOLDS):
    """Development screen, then (only if it passes) a final fit and a single hold-out check."""
    config = config or DatasetConfig()
    feature_columns = list(feature_columns or FEATURE_COLUMNS)
    development, holdout, holdout_start = split_holdout(df, holdout_fraction)

    version = ModelVersion(
        algorithm=algorithm, side=side, timeframe=config.timeframe, horizon=config.horizon,
        stop_mult=config.stop_mult, target_rr=config.target_rr, cost_r=cost_r,
        feature_columns=feature_columns, instruments=sorted(df["instrument"].unique().tolist()),
        trained_through=development.index.max().to_pydatetime(),
        holdout_start=holdout_start.to_pydatetime(), holdout_end=holdout.index.max().to_pydatetime(),
        dev_rows=len(development),
    )

    result = walk_forward_evaluation(development, side, [algorithm], feature_columns, folds,
                                     config.horizon, seed, thresholds, cost_r)
    version.metrics = {"development": result["pooled"]["models"][algorithm],
                       "development_always_enter": result["pooled"]["always_enter"]}
    passing = screen(result, algorithm)
    if not passing:
        version.status = ModelVersion.Status.REJECTED
        version.reason = "Failed the development screen: no threshold cleared the bar. The hold-out was not used."
        version.save()
        return version

    thresholds_stats = result["pooled"]["models"][algorithm]["thresholds"]
    chosen = max(passing, key=lambda key: thresholds_stats[key]["mean_r"])
    version.threshold = float(chosen)

    X_dev = development[feature_columns].to_numpy(dtype=float)
    y_dev = development[f"y_{side}"].to_numpy(dtype=float)
    model = make_models([algorithm], seed)[algorithm]()
    model.fit(X_dev, y_dev.astype(int))
    version.base_rate = float(y_dev.mean())

    p = model.predict_proba(holdout[feature_columns].to_numpy(dtype=float))[:, 1]
    stats = evaluate_predictions(holdout[f"y_{side}"].to_numpy(dtype=float), p,
                                 holdout[f"r_{side}"].to_numpy(dtype=float), version.base_rate,
                                 config.horizon, (version.threshold,), cost_r)
    version.holdout_rows = len(holdout)
    version.metrics["holdout"] = stats

    problems = _holdout_verdict(stats, f"{version.threshold:.2f}")
    if problems:
        version.status = ModelVersion.Status.REJECTED
        version.reason = "Failed the hold-out: " + "; ".join(problems)
        version.save()
        return version

    version.status = ModelVersion.Status.VALIDATED
    version.reason = "Passed the development screen and the hold-out."
    version.save()
    save_model(model, version)
    return version
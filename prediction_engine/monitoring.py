from .evaluation import evaluate_predictions
from .models import ModelCheck, ModelVersion
from .registry import ArtifactError, load_model

MIN_ROWS, MIN_TRADES = 500, 100


def _retire(version, reason):
    version.status = ModelVersion.Status.RETIRED
    version.reason = reason[:300]
    version.save(update_fields=["status", "reason"])


def check_model(version, df):
    """Score a validated model on rows that came after its hold-out. These rows were never used anywhere."""
    new = df[(df.index > version.holdout_end) & df["instrument"].isin(version.instruments)]
    if len(new) < MIN_ROWS:
        return ModelCheck.objects.create(model_version=version, rows=len(new),
                                         detail=f"Only {len(new)} new rows; need {MIN_ROWS}.")
    try:
        model = load_model(version)
    except ArtifactError as exc:
        _retire(version, f"Retired: {exc}")  # fail closed: a model we cannot verify is not used
        return ModelCheck.objects.create(model_version=version, rows=len(new), degraded=True, detail=str(exc))

    side = version.side
    p = model.predict_proba(new[version.feature_columns].to_numpy(dtype=float))[:, 1]
    stats = evaluate_predictions(new[f"y_{side}"].to_numpy(dtype=float), p,
                                 new[f"r_{side}"].to_numpy(dtype=float), version.base_rate,
                                 version.horizon, (version.threshold,), version.cost_r)
    s = stats["thresholds"][f"{version.threshold:.2f}"]

    reasons = []
    if stats["auc"] is not None and stats["auc"] < 0.50:
        reasons.append(f"AUC {stats['auc']:.3f} is below 0.50")
    if s["trades"] >= MIN_TRADES and s["mean_r"] < 0 and s["t_stat"] is not None and s["t_stat"] <= -1.5:
        reasons.append(f"net mean R {s['mean_r']:+.3f} over {s['trades']} trades (t {s['t_stat']:+.1f})")

    degraded = bool(reasons)
    check = ModelCheck.objects.create(
        model_version=version, rows=len(new), trades=s["trades"], auc=stats["auc"], mean_r=s["mean_r"],
        t_stat=s["t_stat"], degraded=degraded, detail="; ".join(reasons) or "No sign of degradation.")
    if degraded:
        _retire(version, "Degraded: " + "; ".join(reasons))
    return check
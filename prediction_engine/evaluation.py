import numpy as np
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

from .features import FEATURE_COLUMNS
from .model_zoo import make_models
from .splits import walk_forward_splits

THRESHOLDS = (0.30, 0.35, 0.40, 0.45)

# The bar a model must clear, fixed before looking at any result
MIN_AUC, MIN_TRADES, MIN_T, MIN_FOLD_SHARE = 0.52, 300, 3.0, 0.8


def trade_stats(r, y, horizon):
    r, y = np.asarray(r, dtype=float), np.asarray(y, dtype=float)
    n = len(r)
    if n == 0:
        return {"trades": 0, "hit_rate": None, "mean_r": None, "se_r": None, "t_stat": None, "total_r": 0.0}
    mean = float(r.mean())
    std = float(r.std(ddof=1)) if n > 1 else 0.0
    se = std / np.sqrt(max(1.0, n / horizon))  # overlapping labels: fewer independent samples than rows
    return {"trades": int(n), "hit_rate": float(y.mean()), "mean_r": mean, "se_r": se,
            "t_stat": mean / se if se > 0 else None, "total_r": float(r.sum())}


def evaluate_predictions(y, p, r, base_rate, horizon, thresholds=THRESHOLDS, cost_r=0.0):
    y, p, r = (np.asarray(a, dtype=float) for a in (y, p, r))
    y_int = y.astype(int)
    net = r - cost_r
    p_safe = np.clip(p, 1e-6, 1 - 1e-6)
    baseline_pred = np.broadcast_to(np.asarray(base_rate, dtype=float), y.shape)

    brier = float(brier_score_loss(y_int, p_safe))
    baseline = float(brier_score_loss(y_int, baseline_pred))
    out = {
        "rows": int(len(y)),
        "base_rate_test": float(y.mean()),
        "auc": float(roc_auc_score(y_int, p)) if len(np.unique(y_int)) == 2 else None,
        "brier": brier,
        "brier_skill": (1 - brier / baseline) if baseline > 0 else None,
        "log_loss": float(log_loss(y_int, p_safe, labels=[0, 1])),
        "thresholds": {},
    }
    for t in thresholds:
        take = p >= t
        out["thresholds"][f"{t:.2f}"] = trade_stats(net[take], y[take], horizon)
    return out


def walk_forward_evaluation(df, side, model_names=None, feature_columns=None, n_splits=5, horizon=24,
                            seed=42, thresholds=THRESHOLDS, cost_r=0.0):
    feature_columns = list(feature_columns or FEATURE_COLUMNS)
    factories = make_models(model_names, seed)
    X = df[feature_columns].to_numpy(dtype=float)
    y = df[f"y_{side}"].to_numpy(dtype=float)
    r = df[f"r_{side}"].to_numpy(dtype=float)

    folds, pooled_y, pooled_r, pooled_base = [], [], [], []
    pooled_p = {name: [] for name in factories}

    for split in walk_forward_splits(df, n_splits=n_splits):
        y_train, y_test, r_test = y[split.train], y[split.test], r[split.test]
        if len(np.unique(y_train)) < 2:
            raise ValueError("A training fold contains only one class. Collect more history.")
        base = float(y_train.mean())

        fold = {
            "fold": split.fold,
            "test_start": split.test_start.isoformat(),
            "test_end": split.test_end.isoformat(),
            "train_rows": int(len(split.train)),
            "test_rows": int(len(split.test)),
            "purged": split.purged,
            "base_rate_train": base,
            "always_enter": trade_stats(r_test - cost_r, y_test, horizon),
            "models": {},
        }
        for name, make in factories.items():
            model = make()
            model.fit(X[split.train], y_train.astype(int))
            p = model.predict_proba(X[split.test])[:, 1]
            fold["models"][name] = evaluate_predictions(y_test, p, r_test, base, horizon, thresholds, cost_r)
            pooled_p[name].append(p)
        folds.append(fold)
        pooled_y.append(y_test)
        pooled_r.append(r_test)
        pooled_base.append(np.full(len(y_test), base))

    all_y, all_r, all_base = np.concatenate(pooled_y), np.concatenate(pooled_r), np.concatenate(pooled_base)
    pooled = {
        "rows": int(len(all_y)),
        "base_rate": float(all_y.mean()),
        "always_enter": trade_stats(all_r - cost_r, all_y, horizon),
        "models": {name: evaluate_predictions(all_y, np.concatenate(ps), all_r, all_base, horizon,
                                              thresholds, cost_r)
                   for name, ps in pooled_p.items()},
    }
    return {"side": side, "cost_r": cost_r, "folds": folds, "pooled": pooled}


def screen(result, model):
    """Thresholds at which a model clears the pre-registered bar. An empty list means no evidence of skill."""
    pooled = result["pooled"]["models"][model]
    if pooled["auc"] is None or pooled["auc"] < MIN_AUC:
        return []

    passing = []
    for key, stats in pooled["thresholds"].items():
        if stats["trades"] < MIN_TRADES or stats["mean_r"] is None or stats["mean_r"] <= 0:
            continue
        if stats["t_stat"] is None or stats["t_stat"] < MIN_T:
            continue
        positive = 0
        for fold in result["folds"]:
            fold_stats = fold["models"][model]["thresholds"][key]
            if fold_stats["trades"] and fold_stats["mean_r"] > 0:
                positive += 1
        if positive / len(result["folds"]) >= MIN_FOLD_SHARE:
            passing.append(key)
    return passing
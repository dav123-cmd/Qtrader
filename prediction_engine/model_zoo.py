DEFAULT_MODELS = ("logistic", "forest", "xgboost", "lightgbm")


def _logistic(seed):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=1000))


def _forest(seed):
    from sklearn.ensemble import RandomForestClassifier
    return RandomForestClassifier(n_estimators=200, max_depth=6, min_samples_leaf=200,
                                  max_features="sqrt", n_jobs=-1, random_state=seed)


def _xgboost(seed):
    from xgboost import XGBClassifier
    return XGBClassifier(n_estimators=300, max_depth=3, learning_rate=0.03, subsample=0.7,
                         colsample_bytree=0.7, min_child_weight=50, reg_lambda=10.0,
                         eval_metric="logloss", n_jobs=-1, random_state=seed, verbosity=0)


def _lightgbm(seed):
    from lightgbm import LGBMClassifier
    return LGBMClassifier(n_estimators=300, num_leaves=8, learning_rate=0.03, min_child_samples=200,
                          subsample=0.7, subsample_freq=1, colsample_bytree=0.7, reg_lambda=10.0,
                          n_jobs=-1, random_state=seed, verbose=-1)


BUILDERS = {"logistic": _logistic, "forest": _forest, "xgboost": _xgboost, "lightgbm": _lightgbm}


def make_models(names=None, seed=42):
    """Returns {name: zero-argument factory}. A fresh model is built for every fold."""
    names = list(names or DEFAULT_MODELS)
    unknown = [n for n in names if n not in BUILDERS]
    if unknown:
        raise ValueError(f"Unknown model(s): {', '.join(unknown)}. Choose from: {', '.join(BUILDERS)}")
    return {name: (lambda build=BUILDERS[name]: build(seed)) for name in names}
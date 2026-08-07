"""Velocity predictive + time-series engine (Python-native: sklearn/statsmodels;
Alteryx's equivalents are R macros).

Model tools output Alteryx-style anchors:
  model  (O) — coefficient / importance summary rows
  report (R) — fit statistics rows
Score / TS Forecast consume the model by node reference. Trained models are cached
by content hash (upstream data signature + config) under DATA_DIR/models.
"""
from __future__ import annotations
import hashlib
import pickle
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

NUMERIC_KINDS = "iufc"


def _coerce_num(s: pd.Series) -> pd.Series:
    if s.dtype.kind in NUMERIC_KINDS:
        return s.astype(float)
    return pd.to_numeric(s.astype(str).str.replace(r"[$,€£₹\s]", "", regex=True), errors="coerce")


def _design(df: pd.DataFrame, features: list[str], train_cols: "list[str] | None" = None):
    """Build the model matrix: numeric columns coerced, categorical one-hot encoded.
    train_cols aligns scoring data to the training design (missing dummies -> 0)."""
    parts = []
    for f_ in features:
        col = df[f_]
        num = _coerce_num(col)
        if num.notna().mean() >= 0.7:  # mostly numeric -> numeric feature
            parts.append(num.rename(f_).to_frame())
        else:
            sv = col.astype(str).fillna("(null)")
            if train_cols is None:  # training: guard against one-hot blowups (Alteryx caps at 32)
                nlev = int(sv.nunique(dropna=False))
                if nlev > 100:
                    raise ValueError(f"Categorical predictor '{f_}' has {nlev} distinct values (max 100). "
                                     f"Group rare values first or drop it from the predictors.")
            parts.append(pd.get_dummies(sv, prefix=f_, dtype=float))
    X = pd.concat(parts, axis=1) if parts else pd.DataFrame(index=df.index)
    if train_cols is not None:
        X = X.reindex(columns=train_cols, fill_value=0.0)
    X = X.fillna(X.mean(numeric_only=True)).fillna(0.0)
    return X


def _is_classification(y: pd.Series) -> bool:
    ny = _coerce_num(y)
    if ny.notna().mean() < 0.7:
        return True
    return ny.nunique(dropna=True) <= 10 and (ny.dropna() == ny.dropna().round()).all() and ny.nunique() <= 10


def _fit_stats_reg(y, yhat, k: int) -> list[dict]:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    ok = ~(np.isnan(y) | np.isnan(yhat))
    y, yhat = y[ok], yhat[ok]
    n = len(y)
    resid = y - yhat
    sse = float((resid ** 2).sum())
    sst = float(((y - y.mean()) ** 2).sum()) or 1e-12
    r2 = 1 - sse / sst
    adj = 1 - (1 - r2) * (n - 1) / max(n - k - 1, 1)
    return [
        {"Statistic": "N", "Value": float(n)},
        {"Statistic": "R-Squared", "Value": round(r2, 6)},
        {"Statistic": "Adj R-Squared", "Value": round(adj, 6)},
        {"Statistic": "RMSE", "Value": round(float(np.sqrt(sse / max(n, 1))), 6)},
        {"Statistic": "MAE", "Value": round(float(np.abs(resid).mean()), 6)},
    ]


def _fit_stats_cls(y, proba, classes) -> list[dict]:
    from sklearn.metrics import accuracy_score, log_loss, roc_auc_score
    yhat = classes[np.argmax(proba, axis=1)]
    out = [
        {"Statistic": "N", "Value": float(len(y))},
        {"Statistic": "Accuracy", "Value": round(float(accuracy_score(y, yhat)), 6)},
    ]
    try:
        out.append({"Statistic": "LogLoss", "Value": round(float(log_loss(y, proba, labels=list(classes))), 6)})
    except Exception:  # noqa: BLE001
        pass
    if len(classes) == 2:
        try:
            out.append({"Statistic": "AUC", "Value": round(float(roc_auc_score((np.asarray(y) == classes[1]).astype(int), proba[:, 1])), 6)})
        except Exception:  # noqa: BLE001
            pass
    return out


def train_model(kind: str, df: pd.DataFrame, cfg: dict) -> dict:
    """Train a model; returns {model, meta, summary(list[dict]), report(list[dict])}."""
    target = cfg.get("target")
    features = [f_ for f_ in (cfg.get("features") or []) if f_ and f_ != target]
    if not target or target not in df.columns:
        raise ValueError("Pick a target column.")
    if not features:
        features = [c for c in df.columns if c != target]
    features = [f_ for f_ in features if f_ in df.columns]
    if not features:
        raise ValueError("Pick at least one predictor column.")
    work = df[[target] + features].dropna(subset=[target])
    if len(work) < 5:
        raise ValueError("Not enough non-null rows to train (need at least 5).")

    y_raw = work[target]
    X = _design(work, features)
    cols = list(X.columns)
    meta: dict[str, Any] = {"kind": kind, "target": target, "features": features, "columns": cols}

    if kind == "linreg":
        import statsmodels.api as sm
        y = _coerce_num(y_raw)
        keep = y.notna()
        Xs = sm.add_constant(X[keep], has_constant="add")
        model = sm.OLS(np.asarray(y[keep], float), np.asarray(Xs, float)).fit()
        names = ["(Intercept)"] + cols
        summary = [{"Variable": nm, "Coefficient": round(float(c), 6),
                    "StdError": round(float(se), 6), "t": round(float(t), 4), "p": round(float(p), 6)}
                   for nm, c, se, t, p in zip(names, model.params, model.bse, model.tvalues, model.pvalues)]
        report = _fit_stats_reg(y[keep], model.predict(np.asarray(Xs, float)), len(cols))
        report.append({"Statistic": "AIC", "Value": round(float(model.aic), 4)})
        meta["classification"] = False
        meta["ols_params"] = [float(v) for v in model.params]
        return {"model": ("ols", meta["ols_params"]), "meta": meta, "summary": summary, "report": report}

    classification = kind == "logreg" or (kind in ("dtree", "rforest", "gbm") and _is_classification(y_raw))
    meta["classification"] = classification
    if classification:
        y = y_raw.astype(str)
    else:
        y = _coerce_num(y_raw)
        keep = y.notna()
        X, y = X[keep], y[keep]

    from sklearn.ensemble import (GradientBoostingClassifier, GradientBoostingRegressor,
                                  RandomForestClassifier, RandomForestRegressor)
    from sklearn.linear_model import LogisticRegression
    from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor
    seed = int(cfg.get("seed", 42) or 42)
    if kind == "logreg":
        est = LogisticRegression(max_iter=2000)
    elif kind == "dtree":
        depth = int(cfg.get("depth", 6) or 6)
        est = DecisionTreeClassifier(max_depth=depth, random_state=seed) if classification else DecisionTreeRegressor(max_depth=depth, random_state=seed)
    elif kind == "rforest":
        trees = int(cfg.get("trees", 100) or 100)
        est = RandomForestClassifier(n_estimators=trees, random_state=seed) if classification else RandomForestRegressor(n_estimators=trees, random_state=seed)
    elif kind == "gbm":
        est = GradientBoostingClassifier(random_state=seed) if classification else GradientBoostingRegressor(random_state=seed)
    else:
        raise ValueError(f"Unknown model kind {kind}")
    est.fit(X, y)

    if kind == "logreg":
        classes = list(est.classes_)
        summary = []
        for ci, cls in enumerate(classes if len(classes) > 2 else classes[1:]):
            coefs = est.coef_[ci if len(classes) > 2 else 0]
            summary.append({"Variable": "(Intercept)", "Class": str(cls),
                            "Coefficient": round(float(est.intercept_[ci if len(classes) > 2 else 0]), 6)})
            summary += [{"Variable": nm, "Class": str(cls), "Coefficient": round(float(c), 6)}
                        for nm, c in zip(cols, coefs)]
    else:
        imp = getattr(est, "feature_importances_", None)
        if imp is None:
            imp = np.zeros(len(cols))
        order = np.argsort(-imp)
        summary = [{"Variable": cols[i], "Importance": round(float(imp[i]), 6)} for i in order]

    if classification:
        proba = est.predict_proba(X)
        report = _fit_stats_cls(np.asarray(y), proba, np.asarray(est.classes_))
    else:
        report = _fit_stats_reg(np.asarray(y, float), est.predict(X), len(cols))
    return {"model": est, "meta": meta, "summary": summary, "report": report}


def score_data(bundle: dict, df: pd.DataFrame, prefix: str = "Score") -> pd.DataFrame:
    """Alteryx Score tool: append prediction(s) to the data stream."""
    meta = bundle["meta"]
    kind = meta.get("kind")
    if kind in ("ets", "arima"):
        raise ValueError("Use TS Forecast for time-series models, not Score.")
    missing = [f_ for f_ in meta["features"] if f_ not in df.columns]
    if missing:
        raise ValueError(f"Data is missing predictor columns: {', '.join(missing[:5])}")
    X = _design(df, meta["features"], train_cols=meta["columns"])
    out = df.copy()
    model = bundle["model"]
    if isinstance(model, tuple) and model[0] == "ols":
        params = np.asarray(model[1], float)
        out[prefix] = params[0] + np.asarray(X, float) @ params[1:]
        return out
    if meta.get("classification"):
        proba = model.predict_proba(X)
        for i, cls in enumerate(model.classes_):
            safe = str(cls).replace(" ", "_")[:40]
            out[f"{prefix}_{safe}"] = np.round(proba[:, i], 6)
        out[prefix] = model.predict(X).astype(str)
    else:
        out[prefix] = np.round(model.predict(X), 6)
    return out


# ------------------------------- time series -------------------------------
def _ts_series(df: pd.DataFrame, y_col: str, date_col: "str | None") -> pd.Series:
    """Build the modelling series: parse+sort the date column and sum duplicate
    timestamps (raw fact tables); without a date column, keep row order."""
    work = df.copy()
    if date_col and date_col in work.columns:
        work["__d"] = pd.to_datetime(work[date_col], errors="coerce")
        work = work.dropna(subset=["__d"]).sort_values("__d")
        series = _coerce_num(work[y_col]).groupby(work["__d"]).sum()
    else:
        series = _coerce_num(work[y_col]).dropna().reset_index(drop=True)
    return series.dropna().astype(float)


def train_ts(kind: str, df: pd.DataFrame, cfg: dict) -> dict:
    y_col = cfg.get("target") or cfg.get("column")
    if not y_col or y_col not in df.columns:
        raise ValueError("Pick the value column to model.")
    date_col = cfg.get("dateCol")
    series = _ts_series(df, y_col, date_col)
    if len(series) < 8:
        raise ValueError("Need at least 8 observations for a time-series model.")
    period = int(cfg.get("period", 0) or 0)
    meta = {"kind": kind, "target": y_col, "dateCol": date_col, "n": int(len(series)),
            "period": period, "series": [float(v) for v in series],
            "last_index": str(series.index[-1]) if hasattr(series, "index") else ""}
    y = np.asarray(series, float)
    if kind == "ets":
        model, spec = _fit_ets(y, cfg, period)
        meta["spec"] = spec
        summary = [{"Parameter": "Error", "Value": spec["error"]},
                   {"Parameter": "Trend", "Value": (spec["trend"] or "none") + (" (damped)" if spec["damped"] else "")},
                   {"Parameter": "Seasonal", "Value": spec["seasonal"] or "none"}]
        summary += [{"Parameter": nm, "Value": round(float(v), 6)}
                    for nm, v in zip(model.model.param_names, model.params) if np.isfinite(v)]
        label = f"ETS({spec['error'][0].upper()},{(spec['trend'] or 'n')[0].upper()}{'d' if spec['damped'] else ''},{(spec['seasonal'] or 'n')[0].upper()})"
    else:  # arima
        model, order, sorder = _fit_arima(y, cfg, period)
        meta["order"], meta["sorder"] = list(order), list(sorder)
        summary = [{"Parameter": nm, "Value": round(float(v), 6)}
                   for nm, v in zip(model.param_names, model.params)]
        label = f"ARIMA({order[0]},{order[1]},{order[2]})" + (
            f"({sorder[0]},{sorder[1]},{sorder[2]})[{period}]" if any(sorder) else "")
    resid = y - np.asarray(model.fittedvalues, float)
    resid = resid[np.isfinite(resid)]
    aicc = float(getattr(model, "aicc", model.aic))
    report = [
        {"Statistic": "Model", "Value": label},
        {"Statistic": "Observations", "Value": float(len(series))},
        {"Statistic": "AICc", "Value": round(aicc, 4)},
        {"Statistic": "AIC", "Value": round(float(model.aic), 4)},
        {"Statistic": "RMSE (in-sample)", "Value": round(float(np.sqrt((resid ** 2).mean())), 6)},
        {"Statistic": "MAE (in-sample)", "Value": round(float(np.abs(resid).mean()), 6)},
    ]
    return {"model": model, "meta": meta, "summary": summary, "report": report}


def _fit_ets(y: np.ndarray, cfg: dict, period: int):
    """True ETS state-space model. Alteryx-style: each component is Auto (AICc-selected)
    or forced additive/multiplicative/none; damped trend Auto/yes/no."""
    from statsmodels.tsa.exponential_smoothing.ets import ETSModel
    positive = bool((y > 0).all())
    seas_ok = period >= 2 and len(y) >= 2 * period

    def _choices(val: str, allow_mul: bool, allow_none: bool):
        v = (val or "auto").lower()
        if v in ("additive", "add"):
            return ["add"]
        if v in ("multiplicative", "mul"):
            return ["mul"] if allow_mul else ["add"]
        if v == "none":
            return [None] if allow_none else ["add"]
        opts = ["add"] + (["mul"] if allow_mul else [])          # auto
        return ([None] + opts) if allow_none else opts

    errors = _choices(cfg.get("errortype", "auto"), positive, False)
    trends = _choices(cfg.get("trendtype", "auto"), False, True)  # mul trend excluded (like R ets default)
    seasonals = _choices(cfg.get("seasontype", "auto"), positive, True) if seas_ok else [None]
    dmp = (cfg.get("damped") or "auto").lower()
    dampeds = [False] if dmp in ("no", "false") else [True] if dmp in ("yes", "true") else [False, True]

    best, best_aicc, best_spec = None, np.inf, None
    for e in errors:
        for t in trends:
            for s in seasonals:
                for dp in ([False] if t is None else dampeds):
                    try:
                        # pandas endog (RangeIndex) required: ETSModel.get_prediction
                        # breaks on numpy input for out-of-sample forecasts
                        m = ETSModel(pd.Series(y), error=e, trend=t, damped_trend=dp, seasonal=s,
                                     seasonal_periods=period if s else None).fit(disp=False)
                        if np.isfinite(m.aicc) and m.aicc < best_aicc:
                            best, best_aicc = m, float(m.aicc)
                            best_spec = {"error": e, "trend": t, "damped": dp, "seasonal": s}
                    except Exception:  # noqa: BLE001 - unstable combo, skip
                        continue
    if best is None:
        raise ValueError("ETS could not fit this series — check the value/date columns.")
    return best, best_spec


def _fit_arima(y: np.ndarray, cfg: dict, period: int):
    """Alteryx-style ARIMA: Auto = grid search by AICc over (p,q) [and seasonal (P,Q)
    when a period is set]; Custom = user-specified orders."""
    from statsmodels.tsa.arima.model import ARIMA
    mode = (cfg.get("mode") or "auto").lower()
    d = int(cfg.get("d", 1) or 0)
    D = int(cfg.get("D", 0) or 0)
    seas = period >= 2 and len(y) >= 2 * period

    def _fit(order, sorder):
        return ARIMA(y, order=order,
                     seasonal_order=(*sorder, period) if (seas and any(sorder)) or (seas and D) else (0, 0, 0, 0),
                     enforce_stationarity=False, enforce_invertibility=False).fit()

    if mode == "custom":
        order = (int(cfg.get("p", 1) or 0), d, int(cfg.get("q", 1) or 0))
        sorder = (int(cfg.get("P", 0) or 0), D, int(cfg.get("Q", 0) or 0)) if seas else (0, 0, 0)
        return _fit(order, sorder), order, sorder
    best, best_aicc, best_o, best_s = None, np.inf, (1, d, 1), (0, 0, 0)
    for p in range(0, 3):
        for q_ in range(0, 3):
            for P_ in ([0, 1] if seas else [0]):
                for Q_ in ([0, 1] if seas else [0]):
                    try:
                        m = _fit((p, d, q_), (P_, D, Q_))
                        if np.isfinite(m.aicc) and m.aicc < best_aicc:
                            best, best_aicc = m, float(m.aicc)
                            best_o, best_s = (p, d, q_), (P_, D, Q_)
                    except Exception:  # noqa: BLE001
                        continue
    if best is None:
        raise ValueError("ARIMA could not fit this series — check the value/date columns.")
    return best, best_o, best_s


def ts_forecast(bundle: dict, cfg: dict) -> list[dict]:
    """Alteryx TS Forecast: point forecasts + two confidence intervals, with Alteryx's
    exact column naming: <name>, <name>_high_95, <name>_low_95, <name>_high_80, <name>_low_80."""
    meta = bundle["meta"]
    model = bundle["model"]
    periods = max(1, min(int(cfg.get("periods", 12) or 12), 1000))
    name = (cfg.get("fieldName") or "forecast").strip() or "forecast"
    ci1 = min(99, max(1, int(cfg.get("ci1", 95) or 95)))   # larger interval
    ci2 = min(99, max(1, int(cfg.get("ci2", 80) or 80)))   # smaller interval
    if ci2 > ci1:
        ci1, ci2 = ci2, ci1

    def _ints(alpha):
        if meta["kind"] == "arima":
            fc = model.get_forecast(periods)
            ci = np.asarray(fc.conf_int(alpha=alpha), float)
            return np.asarray(fc.predicted_mean, float), ci[:, 0], ci[:, 1]
        n = meta["n"]
        pred = model.get_prediction(start=n, end=n + periods - 1)
        frame = pred.summary_frame(alpha=alpha)
        return (np.asarray(frame["mean"], float),
                np.asarray(frame["pi_lower"], float), np.asarray(frame["pi_upper"], float))

    mean, lo1, hi1 = _ints(1 - ci1 / 100)
    _, lo2, hi2 = _ints(1 - ci2 / 100)
    return [{"Period": i + 1, name: round(float(mean[i]), 6),
             f"{name}_high_{ci1}": round(float(hi1[i]), 6), f"{name}_low_{ci1}": round(float(lo1[i]), 6),
             f"{name}_high_{ci2}": round(float(hi2[i]), 6), f"{name}_low_{ci2}": round(float(lo2[i]), 6)}
            for i in range(periods)]


# --------------------------- model evaluation tools ---------------------------
def _reg_metrics(y, yhat) -> list[tuple[str, float]]:
    """Alteryx regression error set: Correlation, RMSE, MAE, MPE, MAPE — with the
    documented substitution (sum-based MPE + WAPE) when actuals touch zero."""
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    ok = np.isfinite(y) & np.isfinite(yhat)
    y, yhat = y[ok], yhat[ok]
    err = y - yhat
    corr = float(np.corrcoef(y, yhat)[0, 1]) if len(y) > 1 and y.std() > 0 and yhat.std() > 0 else 0.0
    out = [("Correlation", corr),
           ("RMSE", float(np.sqrt((err ** 2).mean()))),
           ("MAE", float(np.abs(err).mean()))]
    if (np.abs(y) < 1e-9).any():
        denom = max(float(np.abs(y).sum()), 1e-12)
        out += [("MPE", float(err.sum() / denom)), ("WAPE", float(np.abs(err).sum() / denom))]
    else:
        out += [("MPE", float((err / y).mean())), ("MAPE", float(np.abs(err / y).mean()))]
    return out


def _cls_metrics(y, yhat, proba=None, classes=None, positive: "str | None" = None) -> list[tuple[str, float]]:
    """Alteryx classification set: overall + per-class accuracy, F1 (binary; positive
    class defaults to the last alphabetical level), AUC when probabilities are given."""
    y = np.asarray(y).astype(str)
    yhat = np.asarray(yhat).astype(str)
    out = [("Accuracy", float((y == yhat).mean()))]
    levels = sorted(set(y))
    for c in levels:
        m = y == c
        out.append((f"Accuracy_{c}", float((yhat[m] == c).mean()) if m.any() else 0.0))
    if len(levels) == 2:
        pos = positive if positive in levels else levels[-1]
        tp = float(((y == pos) & (yhat == pos)).sum())
        fp = float(((y != pos) & (yhat == pos)).sum())
        fn = float(((y == pos) & (yhat != pos)).sum())
        prec, rec = tp / max(tp + fp, 1.0), tp / max(tp + fn, 1.0)
        out.append(("F1", float(2 * prec * rec / max(prec + rec, 1e-12))))
        if proba is not None and classes is not None and pos in list(classes):
            from sklearn.metrics import roc_auc_score
            try:
                out.append(("AUC", float(roc_auc_score((y == pos).astype(int),
                                                       proba[:, list(classes).index(pos)]))))
            except Exception:  # noqa: BLE001 - degenerate single-class fold
                pass
    return out


def cross_validate(models: "list[tuple[str, str, dict]]", df: pd.DataFrame, cfg: dict):
    """Alteryx Cross-Validation: retrain each model per fold, predict its holdout fold.
    models = [(label, kind, model_cfg)]. Returns (pred_rows D, fit_rows F): fit measures
    are computed per model per trial over the pooled out-of-fold predictions."""
    folds = min(max(int(cfg.get("folds", 5) or 5), 2), 20)
    trials = min(max(int(cfg.get("trials", 1) or 1), 1), 10)
    seed = int(cfg.get("seed", 42) or 42)
    positive = (cfg.get("positiveClass") or "").strip() or None
    if not models:
        raise ValueError("Connect at least one model tool to the M input.")
    target = models[0][2].get("target")
    for _, _, mc in models:
        if mc.get("target") != target:
            raise ValueError("All models under cross-validation must share the same target.")
    if not target or target not in df.columns:
        raise ValueError(f"The data is missing the target column '{target}'.")
    work = df.dropna(subset=[target]).reset_index(drop=True)
    n = len(work)
    if n < folds * 2:
        raise ValueError(f"Not enough rows ({n}) for {folds}-fold cross-validation.")
    classification = _is_classification(work[target])
    stratified = classification and str(cfg.get("stratified", "yes")).lower() not in ("no", "false")

    pred_rows: list[dict] = []
    fit_rows: list[dict] = []
    for trial in range(1, trials + 1):
        rs = np.random.default_rng(seed + trial - 1)
        fold_of = np.empty(n, int)
        if stratified:  # per-class round-robin keeps fold class balance
            for _, idx in work.groupby(work[target].astype(str)).indices.items():
                idx = rs.permutation(idx)
                fold_of[idx] = np.arange(len(idx)) % folds
        else:
            perm = rs.permutation(n)
            fold_of[perm] = np.arange(n) % folds
        for label, kind, mcfg in models:
            yhat = np.empty(n, object)
            for f_ in range(folds):
                tr, te = work[fold_of != f_], work[fold_of == f_]
                b = train_model(kind, tr, mcfg)
                scored = score_data({"model": b["model"], "meta": b["meta"]}, te, prefix="__p")
                yhat[te.index.to_numpy()] = scored["__p"].to_numpy()
            if classification:
                actual = work[target].astype(str).to_numpy()
                metrics = _cls_metrics(actual, yhat, positive=positive)
            else:
                actual = _coerce_num(work[target]).to_numpy()
                metrics = _reg_metrics(actual, yhat.astype(float))
            fit_rows += [{"Model": label, "Trial": trial, "Measure": m, "Value": round(v, 6)}
                         for m, v in metrics]
            pred_rows += [{"Model": label, "Trial": trial, "Fold": int(fold_of[i]) + 1,
                           "Actual": actual[i] if classification else float(actual[i]),
                           "Predicted": str(yhat[i]) if classification else float(yhat[i])}
                          for i in range(n)]
    return pred_rows, fit_rows


def compare_models(named_bundles: "list[tuple[str, dict]]", df: pd.DataFrame, cfg: dict):
    """Alteryx Model Comparison: score every trained model on a holdout set.
    Returns (err_rows E, pred_rows P)."""
    positive = (cfg.get("positiveClass") or "").strip() or None
    if not named_bundles:
        raise ValueError("Connect model tools to the M input.")
    target = named_bundles[0][1]["meta"].get("target")
    for _, b in named_bundles:
        if b["meta"].get("kind") in ("ets", "arima"):
            raise ValueError("Use TS Compare for ETS / ARIMA models.")
        if b["meta"].get("target") != target:
            raise ValueError("All compared models must predict the same target.")
    if target not in df.columns:
        raise ValueError(f"The holdout data must include the target column '{target}'.")
    work = df.dropna(subset=[target]).reset_index(drop=True)
    if not len(work):
        raise ValueError("The holdout data has no non-null target rows.")
    err_rows: list[dict] = []
    pred_rows: list[dict] = []
    for label, b in named_bundles:
        scored = score_data(b, work, prefix="__p")
        if b["meta"].get("classification"):
            y = work[target].astype(str).to_numpy()
            yhat = scored["__p"].astype(str).to_numpy()
            classes = [str(c) for c in getattr(b["model"], "classes_", [])]
            pcols = [f"__p_{str(c).replace(' ', '_')[:40]}" for c in classes]
            proba = scored[pcols].to_numpy() if all(c in scored.columns for c in pcols) and classes else None
            metrics = _cls_metrics(y, yhat, proba, classes, positive)
            pred_rows += [{"Model": label, "Actual": y[i], "Predicted": yhat[i]} for i in range(len(y))]
        else:
            y = _coerce_num(work[target]).to_numpy()
            yhat = np.asarray(scored["__p"], float)
            metrics = _reg_metrics(y, yhat)
            pred_rows += [{"Model": label, "Actual": float(y[i]), "Predicted": float(yhat[i])}
                          for i in range(len(y))]
        err_rows += [{"Model": label, "Measure": m, "Value": round(v, 6)} for m, v in metrics]
    return err_rows, pred_rows


def ts_compare(named_bundles: "list[tuple[str, dict]]", df: pd.DataFrame) -> tuple:
    """Alteryx TS Compare: forecast each model over the holdout horizon and score it.
    Returns (stat_rows O: ME/RMSE/MAE/MPE/MAPE/MASE, detail_rows: actual vs forecast)."""
    if not named_bundles:
        raise ValueError("Connect ETS or ARIMA tools to the M input.")
    for _, b in named_bundles:
        if b["meta"].get("kind") not in ("ets", "arima"):
            raise ValueError("TS Compare takes ETS / ARIMA models only.")
    tgt = named_bundles[0][1]["meta"]["target"]
    for _, b in named_bundles:
        if b["meta"]["target"] != tgt:
            raise ValueError("All compared models must forecast the same field.")
    if tgt not in df.columns:
        raise ValueError(f"The holdout data must include the value column '{tgt}'.")
    series = _ts_series(df, tgt, named_bundles[0][1]["meta"].get("dateCol"))
    h = len(series)
    if h < 1:
        raise ValueError("The holdout data has no usable rows.")
    actual = np.asarray(series, float)
    stat_rows: list[dict] = []
    detail_rows: list[dict] = []
    for label, b in named_bundles:
        fc = ts_forecast(b, {"periods": h})
        f = np.array([r["forecast"] for r in fc], float)
        err = actual - f
        stats = [("ME", float(err.mean())),
                 ("RMSE", float(np.sqrt((err ** 2).mean()))),
                 ("MAE", float(np.abs(err).mean()))]
        nz = np.abs(actual) > 1e-9
        if nz.any():
            stats += [("MPE", float((err[nz] / actual[nz]).mean())),
                      ("MAPE", float(np.abs(err[nz] / actual[nz]).mean()))]
        train = np.asarray(b["meta"].get("series") or [], float)
        if len(train) > 1:  # MASE: scaled by in-sample one-step naive MAE
            scale = float(np.abs(np.diff(train)).mean())
            if scale > 0:
                stats.append(("MASE", float(np.abs(err).mean() / scale)))
        stat_rows += [{"Model": label, "Measure": m, "Value": round(v, 6)} for m, v in stats]
        detail_rows += [{"Model": label, "Period": i + 1, "Actual": float(actual[i]),
                         "Forecast": float(f[i])} for i in range(h)]
    return stat_rows, detail_rows


# ------------------------------ cache plumbing ------------------------------
_CACHE_VER = "v2"  # bump when bundle meta layout changes (v2: +series/+dateCol)


def bundle_key(input_sig: str, cfg: dict) -> str:
    return hashlib.sha256((_CACHE_VER + "|" + input_sig + "|" + repr(sorted(cfg.items()))).encode()).hexdigest()[:24]


def save_bundle(models_dir: Path, key: str, bundle: dict) -> None:
    models_dir.mkdir(parents=True, exist_ok=True)
    with open(models_dir / f"{key}.pkl", "wb") as f:
        pickle.dump(bundle, f)


def load_bundle(models_dir: Path, key: str) -> "dict | None":
    p = models_dir / f"{key}.pkl"
    if not p.exists():
        return None
    try:
        with open(p, "rb") as f:
            return pickle.load(f)
    except Exception:  # noqa: BLE001
        return None

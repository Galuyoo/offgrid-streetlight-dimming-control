"""Generate focused method-validation and reproducibility outputs.

This script reuses the configuration, feature list, split helper, model helper,
and controller/metric functions from Notebook 03. It intentionally writes only
neutral validation/table outputs and does not run the full manuscript sweep.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path


def _parse_args():
    parser = argparse.ArgumentParser(
        description="Generate method-validation and reproducibility outputs."
    )
    parser.add_argument(
        "--mode",
        default=None,
        help=(
            "Optional Notebook 03 runtime mode override. "
            "Examples: light, review_fast, medium, heavy_lite, heavy."
        ),
    )
    return parser.parse_args()


def _repo_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[1]


REPO_ROOT = _repo_root()
NOTEBOOK_PATH = next((REPO_ROOT / "notebooks").glob("03_reproduce*_core_results.ipynb"))
DATA_PATH = REPO_ROOT / "data" / "processed" / "engineered_metadata.csv"
VALIDATION_OUTDIR = REPO_ROOT / "outputs" / "validation"
TABLE_OUTDIR = REPO_ROOT / "outputs" / "tables"
FIGURE_OUTDIR = REPO_ROOT / "outputs" / "figures"

VALIDATION_OUTDIR.mkdir(parents=True, exist_ok=True)
TABLE_OUTDIR.mkdir(parents=True, exist_ok=True)
FIGURE_OUTDIR.mkdir(parents=True, exist_ok=True)


def _load_notebook_cells() -> list[dict]:
    with NOTEBOOK_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)["cells"]


def _cell_source(cells: list[dict], idx: int) -> str:
    return "".join(cells[idx].get("source", []))


def _exec_notebook_core(requested_mode: str | None = None) -> dict:
    cells = _load_notebook_cells()
    ns: dict = {
        "__name__": "__method_validation__",
        "REPO_ROOT": REPO_ROOT,
        "DATA_PATH": DATA_PATH,
        "CSV_PATH": DATA_PATH,
        "TABLE_OUTDIR": TABLE_OUTDIR,
        "FIGURE_OUTDIR": FIGURE_OUTDIR,
    }

    for idx in [2, 4]:
        exec(_cell_source(cells, idx), ns)

    if requested_mode:
        valid_modes = sorted(ns["MODES"].keys())
        if requested_mode not in ns["MODES"]:
            raise ValueError(
                f"Invalid mode '{requested_mode}'. Valid modes: {valid_modes}"
            )
        ns["MODE"] = requested_mode
        ns["CFG"] = ns["MODES"][requested_mode]
        print("Validation mode override:", requested_mode)

    print("Active validation mode:", ns["MODE"])
    print("Active split seeds:", ns["CFG"]["split_seeds"])
    print("Active model seeds:", ns["CFG"]["model_seeds"])
    print("Active RF grid mode:", ns["CFG"]["rf_grid"])

    ns.update(
        {
            "REPO_ROOT": REPO_ROOT,
            "DATA_PATH": DATA_PATH,
            "CSV_PATH": DATA_PATH,
            "TABLE_OUTDIR": TABLE_OUTDIR,
            "FIGURE_OUTDIR": FIGURE_OUTDIR,
        }
    )

    for idx in [6, 7]:
        exec(_cell_source(cells, idx), ns)

    fit_cell = _cell_source(cells, 9)
    fit_cell = fit_cell.split("\n\n# quick test run on current split", 1)[0]
    exec(fit_cell, ns)

    exec(_cell_source(cells, 10), ns)
    return ns


def _json_value(value) -> str:
    try:
        return json.dumps(value, sort_keys=True)
    except TypeError:
        return json.dumps(str(value))


def _ci95(values) -> tuple[float, float, float]:
    np = CORE["np"]
    pd = CORE["pd"]
    x = pd.Series(values).dropna().astype(float)
    if len(x) == 0:
        return float("nan"), float("nan"), float("nan")
    mean = float(x.mean())
    if len(x) == 1:
        return mean, mean, mean
    std = float(x.std(ddof=1))
    half_width = 1.96 * std / float(np.sqrt(len(x)))
    return mean, mean - half_width, mean + half_width


def write_feature_tables() -> None:
    pd = CORE["pd"]
    features = list(CORE["FEATURES"])
    raw = pd.read_csv(DATA_PATH, nrows=0)
    columns = list(raw.columns)
    feature_metadata = {
        "avg_voltage": ("Mean discharge voltage over the cycle.", "V", "numeric_continuous", "voltage"),
        "voltage_drop": ("Start-to-end voltage decrease over the cycle.", "V", "numeric_continuous", "voltage"),
        "voltage_gradient": ("Estimated voltage change rate over the cycle.", "V/s", "numeric_continuous", "voltage"),
        "voltage_std": ("Standard deviation of discharge voltage over the cycle.", "V", "numeric_continuous", "voltage"),
        "avg_current": ("Mean discharge current over the cycle.", "A", "numeric_continuous", "current"),
        "max_current": ("Maximum observed current magnitude over the cycle.", "A", "numeric_continuous", "current"),
        "current_std": ("Standard deviation of discharge current over the cycle.", "A", "numeric_continuous", "current"),
        "initial_temp": ("Initial measured temperature for the cycle.", "degC", "numeric_continuous", "temperature"),
        "final_temp": ("Final measured temperature for the cycle.", "degC", "numeric_continuous", "temperature"),
        "temp_rise": ("Final temperature minus initial temperature.", "degC", "numeric_continuous", "temperature"),
        "energy_approx": ("Approximate cycle energy derived from voltage, current, and duration.", "approx_Ws", "numeric_continuous", "energy"),
        "start_voltage": ("Voltage at the start of the cycle.", "V", "numeric_continuous", "voltage"),
        "end_voltage": ("Voltage at the end of the cycle.", "V", "numeric_continuous", "voltage"),
    }

    active = pd.DataFrame(
        [
            {
                "feature_order": i,
                "column": feature,
                "description": feature_metadata[feature][0],
                "unit": feature_metadata[feature][1],
                "type": feature_metadata[feature][2],
                "feature_family": feature_metadata[feature][3],
                "source": "FEATURES list in Notebook 03 and engineered_metadata.csv",
                "active_model_input": True,
            }
            for i, feature in enumerate(features, start=1)
        ]
    )
    active.to_csv(TABLE_OUTDIR / "feature_specification_active_model.csv", index=False)

    def role_for(column: str) -> str:
        if column in features:
            return "active_model_input"
        if column == CORE["TARGET"]:
            return "target"
        if column == CORE["GROUP_COL"]:
            return "grouping_column"
        if column in {"uid", "filename", "type", "test_id"}:
            return "identifier_or_metadata"
        return "available_engineered_or_metadata_column"

    engineered = pd.DataFrame(
        {
            "column": columns,
            "in_active_model_features": [c in features for c in columns],
            "role": [role_for(c) for c in columns],
        }
    )
    engineered.to_csv(TABLE_OUTDIR / "engineered_columns.csv", index=False)


def write_hyperparameter_table() -> None:
    pd = CORE["pd"]
    rows = [
        ("MODE", CORE["MODE"], "Notebook 03 configuration", "Script runs the selected notebook mode."),
        ("RF grid mode", CORE["CFG"]["rf_grid"], "CFG['rf_grid']", "Active Random Forest grid key."),
        ("RF grid values", CORE["RF_GRIDS"][CORE["CFG"]["rf_grid"]], "RF_GRIDS[CFG['rf_grid']]", ""),
        ("alpha values", CORE["ROBUST_ALPHAS"], "ROBUST_ALPHAS", "Residual-quantile buffer alpha values in the main configuration."),
        ("buffer modes", CORE["ROBUST_BUFFER_MODES"], "ROBUST_BUFFER_MODES", ""),
        ("H values", CORE["NIGHTS_H"], "NIGHTS_H", "Night horizons in hours."),
        ("budgets", CORE["BUDGETS"], "BUDGETS", "Manuscript budget values."),
        ("extended budgets", CORE["BUDGETS_EXT"], "BUDGETS_EXT", "Includes the extra low-budget sweep value."),
        ("phase floors", CORE["PHASE_FLOORS"], "PHASE_FLOORS", ""),
        ("phase split", CORE["PHASE_SPLIT"], "PHASE_SPLIT", ""),
        ("S_MIN", CORE["S_MIN"], "S_MIN", "Fixed safety scan lower bound."),
        ("S_MAX", CORE["S_MAX"], "S_MAX", "Fixed safety scan upper bound."),
        ("adaptive window", CORE["ADAPT_WINDOW"], "ADAPT_WINDOW", ""),
        ("adaptive gain config", CORE["ADAPT_KP"], "ADAPT_KP", "Notebook configuration value."),
        ("adaptive gain used in sweep calls", 0.02, "adaptive_controller_exp(kappa=0.02)", "Direct value used by existing Notebook 03 sweep calls."),
        ("adaptive init", CORE["SAFETY_INIT"], "SAFETY_INIT", ""),
        ("split seeds", CORE["CFG"]["split_seeds"], "CFG['split_seeds']", ""),
        ("model seeds", CORE["CFG"]["model_seeds"], "CFG['model_seeds']", ""),
        ("IQR cleaning enabled", CORE["USE_IQR_CLEANING"], "USE_IQR_CLEANING", ""),
        ("IQR applied to test", CORE["IQR_APPLY_TO_TEST"], "IQR_APPLY_TO_TEST", ""),
        ("IQR multiplier", 1.5, "make_split", "Bounds are Q1 - 1.5*IQR and Q3 + 1.5*IQR."),
        ("test battery fraction", CORE["TEST_BATTERY_FRAC"], "TEST_BATTERY_FRAC", "Grouped held-out battery fraction."),
        ("group CV splits", CORE["N_GROUP_CV_SPLITS"], "N_GROUP_CV_SPLITS", ""),
        ("hysteresis", CORE["HYSTERESIS"], "HYSTERESIS", ""),
        ("ramp limit", CORE["RAMP_LIMIT"], "RAMP_LIMIT", ""),
    ]
    out = pd.DataFrame(
        {
            "setting": [r[0] for r in rows],
            "value": [_json_value(r[1]) for r in rows],
            "source": [r[2] for r in rows],
            "note": [r[3] for r in rows],
        }
    )
    out.to_csv(TABLE_OUTDIR / "hyperparameter_table.csv", index=False)


def write_run_metadata(requested_mode: str | None) -> None:
    metadata = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "requested_mode": requested_mode,
        "active_mode": CORE["MODE"],
        "split_seeds": CORE["CFG"]["split_seeds"],
        "model_seeds": CORE["CFG"]["model_seeds"],
        "rf_grid": CORE["CFG"]["rf_grid"],
        "run_catboost": CORE["CFG"].get("run_catboost", False),
        "data_path": str(DATA_PATH),
        "notebook_path": str(NOTEBOOK_PATH),
        "note": (
            "Generated by scripts/generate_method_validation_outputs.py. "
            "Coverage is empirical held-out grouped-test coverage, not a formal guarantee."
        ),
    }
    (VALIDATION_OUTDIR / "run_metadata.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _fit_artifacts():
    artifacts = []
    for split_seed in CORE["CFG"]["split_seeds"]:
        df_train, df_test = CORE["make_split"](
            CORE["df0"],
            split_seed=split_seed,
            use_iqr=CORE["USE_IQR_CLEANING"],
            protocol="standard",
            early_frac=CORE["SHIFT_EARLY_FRAC"],
            late_frac=CORE["SHIFT_LATE_FRAC"],
            min_cycles=CORE["SHIFT_MIN_CYCLES"],
            order_col=CORE["SHIFT_ORDER_COL"],
        )
        for model_seed in CORE["CFG"]["model_seeds"]:
            t0 = time.perf_counter()
            art = CORE["fit_predict"](df_train, df_test, model_name="rf", model_seed=model_seed)
            fit_predict_seconds = time.perf_counter() - t0
            artifacts.append(
                {
                    "split_seed": split_seed,
                    "model_seed": model_seed,
                    "df_train": df_train,
                    "df_test": df_test,
                    "art": art,
                    "fit_predict_seconds": fit_predict_seconds,
                }
            )
    return artifacts


def write_coverage_validation(artifacts) -> None:
    np = CORE["np"]
    pd = CORE["pd"]
    alpha = 0.20
    rows = []
    total_n = 0
    total_covered = 0

    for item in artifacts:
        art = item["art"]
        q_alpha = float(np.quantile(art["resid"], 1.0 - alpha))
        y_safe = np.maximum(0.0, np.asarray(art["y_hat"], dtype=float) - q_alpha)
        y_true = np.asarray(art["y_true"], dtype=float)
        covered = y_true >= y_safe
        n = int(len(covered))
        covered_count = int(covered.sum())
        total_n += n
        total_covered += covered_count
        rows.append(
            {
                "row_type": "run",
                "coverage_label": "empirical held-out grouped-test coverage: y_true >= y_safe",
                "alpha": alpha,
                "split_seed": item["split_seed"],
                "model_seed": item["model_seed"],
                "model": art["model"],
                "n_test": n,
                "covered_count": covered_count,
                "coverage": covered_count / n if n else np.nan,
                "q_alpha_seconds": q_alpha,
                "mean_coverage_across_runs": np.nan,
                "std_coverage_across_runs": np.nan,
                "ci95_low_across_runs": np.nan,
                "ci95_high_across_runs": np.nan,
                "pooled_coverage": np.nan,
            }
        )

    run_coverages = [r["coverage"] for r in rows if r["row_type"] == "run"]
    mean_cov, ci_low, ci_high = _ci95(run_coverages)
    ci_low = max(0.0, ci_low)
    ci_high = min(1.0, ci_high)
    std_cov = float(pd.Series(run_coverages).std(ddof=1)) if len(run_coverages) > 1 else 0.0
    rows.append(
        {
            "row_type": "summary",
            "coverage_label": "empirical held-out grouped-test coverage: y_true >= y_safe",
            "alpha": alpha,
            "split_seed": np.nan,
            "model_seed": np.nan,
            "model": "rf",
            "n_test": total_n,
            "covered_count": total_covered,
            "coverage": np.nan,
            "q_alpha_seconds": np.nan,
            "mean_coverage_across_runs": mean_cov,
            "std_coverage_across_runs": std_cov,
            "ci95_low_across_runs": ci_low,
            "ci95_high_across_runs": ci_high,
            "pooled_coverage": total_covered / total_n if total_n else np.nan,
        }
    )
    pd.DataFrame(rows).to_csv(VALIDATION_OUTDIR / "coverage_validation.csv", index=False)


def write_computational_timing(first_item) -> None:
    np = CORE["np"]
    pd = CORE["pd"]
    RandomForestRegressor = CORE["RandomForestRegressor"]

    df_train = first_item["df_train"]
    df_test = first_item["df_test"]
    art = first_item["art"]
    model_seed = first_item["model_seed"]
    X_train = df_train[CORE["FEATURES"]].to_numpy()
    y_train = df_train[CORE["TARGET"]].to_numpy().astype(float)
    X_test = df_test[CORE["FEATURES"]].to_numpy()
    X_single = X_test[:1]

    t0 = time.perf_counter()
    final = RandomForestRegressor(random_state=model_seed, n_jobs=-1, **art["best_params"])
    final.fit(X_train, y_train)
    final_fit_seconds = time.perf_counter() - t0

    single_ms = []
    for _ in range(500):
        t0 = time.perf_counter()
        final.predict(X_single)
        single_ms.append((time.perf_counter() - t0) * 1000.0)

    batch_ms = []
    for _ in range(100):
        t0 = time.perf_counter()
        final.predict(X_test)
        batch_ms.append((time.perf_counter() - t0) * 1000.0)

    buffer_ms = []
    for _ in range(500):
        t0 = time.perf_counter()
        np.quantile(art["resid"], 0.80)
        buffer_ms.append((time.perf_counter() - t0) * 1000.0)

    def timing_row(task: str, values_ms, repeats: int, samples_per_call: int) -> dict:
        values = np.asarray(values_ms, dtype=float)
        return {
            "task": task,
            "model": "rf",
            "n_repeats": repeats,
            "samples_per_call": samples_per_call,
            "median_ms": float(np.median(values)),
            "p95_ms": float(np.percentile(values, 95)),
            "total_seconds": float(values.sum() / 1000.0),
        }

    rows = [
        timing_row("single_cycle_prediction", single_ms, len(single_ms), 1),
        timing_row("batch_prediction", batch_ms, len(batch_ms), len(X_test)),
        timing_row("buffer_quantile_computation", buffer_ms, len(buffer_ms), len(art["resid"])),
        {
            "task": "final_model_training",
            "model": "rf",
            "n_repeats": 1,
            "samples_per_call": len(X_train),
            "median_ms": final_fit_seconds * 1000.0,
            "p95_ms": final_fit_seconds * 1000.0,
            "total_seconds": final_fit_seconds,
        },
        {
            "task": "fit_predict_with_grid_cv_and_oof",
            "model": "rf",
            "n_repeats": 1,
            "samples_per_call": len(X_train),
            "median_ms": first_item["fit_predict_seconds"] * 1000.0,
            "p95_ms": first_item["fit_predict_seconds"] * 1000.0,
            "total_seconds": first_item["fit_predict_seconds"],
        },
    ]
    pd.DataFrame(rows).to_csv(VALIDATION_OUTDIR / "computational_timing.csv", index=False)


def write_alpha_sensitivity(artifacts) -> None:
    np = CORE["np"]
    pd = CORE["pd"]
    alpha_values = [0.10, 0.20, 0.30]
    rows = []

    for item in artifacts:
        art = item["art"]
        y_train = art["y_train"]
        oof = art["oof"]
        resid = art["resid"]
        y_true = art["y_true"]
        y_hat = art["y_hat"]

        for alpha in alpha_values:
            qbuf = float(np.quantile(resid, 1.0 - alpha))
            for H in CORE["NIGHTS_H"]:
                T = float(H) * 3600.0
                for budget in CORE["BUDGETS"]:
                    s_star, _, _ = CORE["choose_fixed_safety"](
                        y_train,
                        oof,
                        T,
                        qbuf,
                        CORE["PHASE_FLOORS"],
                        CORE["PHASE_SPLIT"],
                        budget=float(budget),
                        s_grid=CORE["S_GRID"],
                    )
                    pct = CORE["ml_pct_from_forecast"](
                        y_hat,
                        T,
                        s_star,
                        qbuf,
                        CORE["PHASE_FLOORS"],
                        CORE["PHASE_SPLIT"],
                    )
                    pct = CORE["apply_hysteresis_and_ramp"](
                        pct,
                        CORE["HYSTERESIS"],
                        CORE["RAMP_LIMIT"],
                    )
                    metrics = CORE["simulate_metrics_from_pct_eff"](
                        pct_eff=pct,
                        T=T,
                        y_true=y_true,
                        floors=CORE["PHASE_FLOORS"],
                        split=CORE["PHASE_SPLIT"],
                        priority=CORE["PRIORITY"],
                    )
                    rows.append(
                        {
                            "split_seed": item["split_seed"],
                            "model_seed": item["model_seed"],
                            "model": "rf",
                            "policy": "ML fixed (train-selected)",
                            "buffer_mode": "fixed",
                            "alpha": float(alpha),
                            "Night_h": float(H),
                            "Budget": float(budget),
                            "qbuf_seconds": qbuf,
                            "Safety": float(s_star),
                            "blackout_rate": float(metrics["blackout_rate"]),
                            "energy_saving": float(metrics["energy_saving"]),
                            "unmet_minutes_blackout_p90": float(metrics["unmet_minutes_blackout_p90"]),
                        }
                    )

    out = pd.DataFrame(rows)
    out.to_csv(VALIDATION_OUTDIR / "alpha_sensitivity.csv", index=False)


if __name__ == "__main__":
    ARGS = _parse_args()
    REQUESTED_MODE = ARGS.mode or os.environ.get("VALIDATION_MODE")

    if REQUESTED_MODE:
        print("Requested validation mode:", REQUESTED_MODE)
    else:
        print("Requested validation mode: Notebook 03 default")

    CORE = _exec_notebook_core(requested_mode=REQUESTED_MODE)
    write_run_metadata(REQUESTED_MODE)
    write_feature_tables()
    write_hyperparameter_table()
    FIT_ARTIFACTS = _fit_artifacts()
    write_coverage_validation(FIT_ARTIFACTS)
    write_computational_timing(FIT_ARTIFACTS[0])
    write_alpha_sensitivity(FIT_ARTIFACTS)

    print("Completed validation mode:", CORE["MODE"])
    print("Wrote validation outputs to:", VALIDATION_OUTDIR)
    print("Wrote table outputs to:", TABLE_OUTDIR)

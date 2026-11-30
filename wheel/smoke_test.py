"""Check that the installed XGBoost is the CUDA build of the fork, and that it trains.

    python smoke_test.py --device cpu --commit <fork commit SHA>
    python smoke_test.py --device cuda

Needs only xgboost and its own dependencies. The same CUDA wheel must pass with
--device cpu on machines without a GPU.
"""

import argparse
import json
import warnings

import numpy as np
import xgboost as xgb


def check_build(commit):
    info = xgb.build_info()
    print(f"xgboost {xgb.__version__} from {info['libxgboost']}")
    if not info["USE_CUDA"]:
        raise SystemExit("FAILED: xgboost was built without CUDA")
    if commit and not xgb.__version__.endswith(f"+g{commit[:9]}"):
        raise SystemExit(f"FAILED: expected a build of commit {commit[:9]}")


def check_training(device):
    rng = np.random.default_rng(0)
    n_rows, n_cats = 5000, 50
    cats = rng.integers(n_cats, size=n_rows)
    X = np.column_stack([cats, rng.normal(size=n_rows)]).astype(np.float32)
    y = rng.random(n_rows) < rng.random(n_cats)[cats]
    dtrain = xgb.DMatrix(X, y, feature_types=["c", "q"], enable_categorical=True)
    params = {
        "objective": "binary:logistic",
        "device": device,
        "tree_method": "hist",
        "max_cat_to_onehot": 2,  # use partition splits, where cat_order applies
        # only in the fork: stock XGBoost just warns that these are "not used"
        "cat_order": "tree",
        "cat_reg_lambda": 10.0,
        "validate_parameters": True,
    }

    # XGBoost only warns about unknown parameters, or if it falls back to the CPU
    evals_result = {}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        booster = xgb.train(
            params,
            dtrain,
            num_boost_round=5,
            evals=[(dtrain, "train")],
            evals_result=evals_result,
            verbose_eval=False,
        )
    if caught:
        messages = "\n".join(str(w.message) for w in caught)
        raise SystemExit(f"FAILED: unexpected warnings:\n{messages}")

    config = json.loads(booster.save_config())
    used = config["learner"]["generic_param"]["device"]
    if used.split(":")[0] != device:
        raise SystemExit(f"FAILED: trained on {used}, not {device}")

    logloss = evals_result["train"]["logloss"]
    if not logloss[-1] < logloss[0]:
        raise SystemExit(f"FAILED: logloss did not improve: {logloss}")
    print(f"trained on {used}, logloss {logloss[0]:.4f} -> {logloss[-1]:.4f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=["cpu", "cuda"], required=True)
    parser.add_argument("--commit", help="fork commit the wheel must be built from")
    args = parser.parse_args()

    check_build(args.commit)
    check_training(args.device)
    print("OK")


if __name__ == "__main__":
    main()

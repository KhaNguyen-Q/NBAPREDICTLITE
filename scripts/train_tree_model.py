"""XGBoost game model: calibrated P(home win) per game from every allowlisted feature."""
import os
import sys

from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.services.game_model import game_feature_columns  # noqa: E402
from scripts.game_training import train_and_register  # noqa: E402

TREE_MODEL_PATH = "models/xgb_tree_model.pkl"


def tree_estimator():
    # Shallow, slow-learning trees: a few thousand games do not support the defaults (depth 6, lr 0.3).
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("model", XGBClassifier(
            n_estimators=300, max_depth=3, learning_rate=0.03, subsample=0.8, colsample_bytree=0.8,
            min_child_weight=10, reg_lambda=2.0, eval_metric="logloss", n_jobs=1, random_state=42,
        )),
    ])


def train_tree_model(rows=None):
    return train_and_register("xgb_tree_model", tree_estimator(), game_feature_columns(),
                              TREE_MODEL_PATH, "xgb_tree_model", rows=rows)


def main():
    train_tree_model()


if __name__ == '__main__':
    main()

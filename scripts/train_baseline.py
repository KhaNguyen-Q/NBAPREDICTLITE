"""Logistic baseline: one calibrated P(home win) per game from a small set of form/rest differences.

Every other team model is judged against this one on the same time-based holdout
(see scripts/game_training.py and scripts/model_promotion.py).
"""
import os
import sys

from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.services.game_model import BASELINE_COLUMNS  # noqa: E402
from scripts.game_training import train_and_register  # noqa: E402

MODEL_PATH = "models/logistic_baseline.pkl"


def baseline_estimator():
    return Pipeline([
        ('imputer', SimpleImputer(strategy='median')),
        ('scaler', StandardScaler()),
        ('model', LogisticRegression(max_iter=5000, C=1.0, random_state=42)),
    ])


def train_baseline(rows=None):
    return train_and_register("logistic_baseline", baseline_estimator(), BASELINE_COLUMNS,
                              MODEL_PATH, "logistic_baseline", rows=rows)


if __name__ == '__main__':
    train_baseline()

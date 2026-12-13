from pathlib import Path

import pytest
from app.ml.risk_model import NaiveBayesRiskScorer


ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def scorer():
    return NaiveBayesRiskScorer(
        model_path=str(ROOT / "mlops" / "models" / "current" / "risk_model.json")
    )

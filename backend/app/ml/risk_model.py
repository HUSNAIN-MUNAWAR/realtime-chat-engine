from __future__ import annotations
import json
import math
import time
from pathlib import Path
from app.core.config import settings
from app.observability.metrics import ML_LATENCY, ML_PREDICTIONS


class ModelArtifactError(RuntimeError):
    """Raised when the configured risk model cannot be used safely."""


class NaiveBayesRiskScorer:
    def __init__(self, model_path: str | None = None) -> None:
        self.model_path = Path(model_path or settings.risk_model_path)
        self.model = self._load_model()
        self.loaded_from_artifact = True

    def _load_model(self) -> dict:
        if not self.model_path.is_file():
            raise ModelArtifactError(
                f"Risk model artifact is missing: {self.model_path}"
            )
        try:
            model = json.loads(self.model_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ModelArtifactError(
                f"Risk model artifact is unreadable or corrupt: {self.model_path}"
            ) from exc
        if not isinstance(model, dict):
            raise ModelArtifactError("Risk model artifact must contain a JSON object")
        required = {
            "version",
            "labels",
            "priors",
            "token_log_probs",
            "unknown_log_probs",
            "risk_keywords",
        }
        if not required.issubset(model) or not isinstance(model["version"], str):
            raise ModelArtifactError(
                "Risk model artifact is missing its required classifier fields"
            )
        labels = model["labels"]
        if (
            not model["version"].strip()
            or not isinstance(labels, list)
            or any(not isinstance(label, str) for label in labels)
            or not {"clean", "risky"}.issubset(labels)
        ):
            raise ModelArtifactError(
                "Risk model artifact must define clean and risky labels"
            )
        if not isinstance(model["risk_keywords"], list) or any(
            not isinstance(keyword, str) for keyword in model["risk_keywords"]
        ):
            raise ModelArtifactError("Risk model artifact has invalid field types")
        for field in ("priors", "token_log_probs", "unknown_log_probs"):
            if not isinstance(model[field], dict):
                raise ModelArtifactError("Risk model artifact has invalid field types")
        for label in labels:
            if not isinstance(model["priors"].get(label), (int, float)):
                raise ModelArtifactError(
                    "Risk model artifact has invalid probabilities"
                )
            token_probs = model["token_log_probs"].get(label)
            if not isinstance(token_probs, dict) or any(
                not isinstance(probability, (int, float))
                for probability in token_probs.values()
            ):
                raise ModelArtifactError(
                    "Risk model artifact has invalid token probabilities"
                )
            if not isinstance(model["unknown_log_probs"].get(label), (int, float)):
                raise ModelArtifactError(
                    "Risk model artifact has invalid unknown probabilities"
                )
        return model

    @property
    def version(self) -> str:
        return self.model["version"]

    def predict(self, text: str) -> dict:
        start = time.perf_counter()
        clean_text = text.lower().strip()
        tokens = [
            tok.strip(".,!?;:()[]{}\"'").lower()
            for tok in clean_text.split()
            if tok.strip()
        ]
        labels = self.model.get("labels", ["clean", "risky"])
        scores: dict[str, float] = {}
        for label in labels:
            prior = max(float(self.model.get("priors", {}).get(label, 0.5)), 1e-9)
            score = math.log(prior)
            probs = self.model.get("token_log_probs", {}).get(label, {})
            unknown = float(
                self.model.get("unknown_log_probs", {}).get(label, math.log(1e-5))
            )
            for tok in tokens:
                score += float(probs.get(tok, unknown))
            scores[label] = score
        risky = scores.get("risky", -10.0)
        clean = scores.get("clean", -10.0)
        prob_risky = 1.0 / (1.0 + math.exp(min(max(clean - risky, -50), 50)))
        for phrase in self.model.get("risk_keywords", []):
            if phrase in clean_text:
                prob_risky = max(prob_risky, 0.72)
        label = (
            "risky"
            if prob_risky >= 0.7
            else "review"
            if prob_risky >= 0.45
            else "clean"
        )
        latency_ms = (time.perf_counter() - start) * 1000
        ML_PREDICTIONS.labels(label=label, model_version=self.version).inc()
        ML_LATENCY.observe(latency_ms / 1000)
        return {
            "score": round(float(prob_risky), 4),
            "label": label,
            "model_version": self.version,
            "latency_ms": round(latency_ms, 3),
        }


risk_scorer = NaiveBayesRiskScorer()

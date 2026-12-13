"""
Ensemble prediction system combining 4 ML models.
"""
import logging
import numpy as np
import pandas as pd
from typing import Dict, Tuple, Optional
from django.conf import settings
from .loader import model_loader
from .signal_generator import SignalGenerator, EnsembleResult
from .prediction_analyzer import prediction_analyzer

logger = logging.getLogger(__name__)

from .john_features import FEATURE_COLUMNS, feature_frame  # noqa: F401  (re-exported)


def create_feature_dataframe(*team_names: str) -> pd.DataFrame:
    """
    One row of the 14 features per team name, scored with the same ciphers
    as John's training data (see john_features.py).
    """
    return feature_frame(*team_names)


class EnsemblePredictor:
    """
    Ensemble system that combines predictions from 4 ML models.
    """

    MODEL_NAMES = ['lasso', 'xgboost', 'linear', 'model4']

    def __init__(self):
        """Initialize ensemble predictor."""
        self.model_loader = model_loader
        self.signal_generator = SignalGenerator()
        self._validate_models()

    def _validate_models(self) -> None:
        """Validate that all required models are loaded."""
        loaded_models = self.model_loader.get_loaded_models()
        missing_models = [m for m in self.MODEL_NAMES if m not in loaded_models]

        if missing_models:
            logger.warning(f"Missing models: {missing_models}")
        else:
            logger.info("All ensemble models loaded successfully")

    def create_feature_vector(self, team1_name: str, team2_name: str) -> pd.DataFrame:
        """Features for both teams: row 0 is team1, row 1 is team2."""
        return create_feature_dataframe(team1_name, team2_name)

    def predict(
        self,
        features: pd.DataFrame,
        team1_name: str,
        team2_name: str
    ) -> Optional[Tuple[EnsembleResult, Dict[str, float]]]:
        """
        Make ensemble prediction using all models.

        Each model predicts the Sumerian value for both teams (John's models
        were trained to predict Sumerian from the other ciphers). The higher
        value is the stronger side, so each model votes for that team, with a
        share of p1 / (p1 + p2) as its probability for team1.

        Returns:
            Tuple of (EnsembleResult, raw_predictions) where raw_predictions holds
            each model's team1 value, or None if prediction fails
        """
        raw_predictions = {}
        team1_shares = {}
        for model_name in self.MODEL_NAMES:
            try:
                prediction = self.model_loader.predict(model_name, features)
                if prediction is None or len(prediction) < 2:
                    logger.warning(f"Model {model_name} returned no prediction")
                    continue
                p1, p2 = float(prediction[0]), float(prediction[1])
                raw_predictions[model_name] = p1
                raw_predictions[f'{model_name}_team2'] = p2
                total = abs(p1) + abs(p2)
                team1_shares[model_name] = abs(p1) / total if total else 0.5
                logger.debug(f"{model_name}: {team1_name} {p1:.2f}, {team2_name} {p2:.2f}")
            except Exception as e:
                logger.error(f"Error getting prediction from {model_name}: {e}")

        if not team1_shares:
            logger.error("No models produced valid predictions")
            return None

        ensemble_result = self.signal_generator.generate_signal(
            team1_shares,
            team1_name,
            team2_name
        )
        return ensemble_result, raw_predictions

    def predict_game(
        self,
        team1_gematria: Dict[str, int],
        team2_gematria: Dict[str, int],
        team1_name: str,
        team2_name: str
    ) -> Optional[Dict]:
        """
        Make complete game prediction for two team names.
        The gematria dicts are kept for callers but the models score the
        names with john_features, which matches their training data.
        """
        try:
            features = self.create_feature_vector(team1_name, team2_name)
            result = self.predict(features, team1_name, team2_name)
            if result is None:
                return None

            ensemble_result, raw_predictions = result
            team1_values = {m: raw_predictions[m] for m in self.MODEL_NAMES if m in raw_predictions}
            analysis_summary = prediction_analyzer.create_analysis_summary(team1_values)

            return {
                'ensemble_result': ensemble_result,
                'raw_predictions': raw_predictions,
                'features': features.iloc[0].tolist(),
                'features_team2': features.iloc[1].tolist(),
                'analysis': analysis_summary,
                'team1_name': team1_name,
                'team2_name': team2_name
            }

        except Exception as e:
            logger.error(f"Error in predict_game: {e}")
            return None

    def get_model_status(self) -> Dict[str, bool]:
        """
        Get status of all ensemble models.
        
        Returns:
            Dictionary mapping model names to loaded status
        """
        return {
            model_name: self.model_loader.is_model_loaded(model_name)
            for model_name in self.MODEL_NAMES
        }


# Global instance
ensemble_predictor = EnsemblePredictor()

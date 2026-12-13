import math

from django.test import SimpleTestCase

from apps.models_ml.ensemble import ensemble_predictor
from apps.models_ml.john_features import (
    DEFAULT_L, FEATURE_COLUMNS, feature_frame, gematria_features, l_from_linear,
)
from apps.models_ml.loader import model_loader


class JohnFeatureTests(SimpleTestCase):
    """Cipher values must match rows of John's training CSV."""

    def test_matches_rows_from_johns_data(self):
        # Two-letter rows taken from "New Data - 3-10-2025 (8).csv"
        rows = {
            'ot': {'Ordinal': 35, 'Reduction': 8, 'Latin': 150, 'Fibonacci': 157,
                   'Chaldean': 11, 'BibleStudy': 118, 'Trigonal': 330, 'Reverse': 19},
            'tn': {'Ordinal': 34, 'Reduction': 7, 'Latin': 140, 'Fibonacci': 246,
                   'Chaldean': 9, 'BibleStudy': 114, 'Trigonal': 315, 'Reverse': 20},
            'su': {'Ordinal': 40, 'Reduction': 4, 'Latin': 290, 'Fibonacci': 29,
                   'Chaldean': 9, 'BibleStudy': 140, 'Trigonal': 421, 'Reverse': 14},
        }
        for text, expected in rows.items():
            values = gematria_features(text)
            for column, value in expected.items():
                self.assertEqual(values[column], value, f'{text} {column}')

    def test_sumerian_and_satanic(self):
        v = gematria_features('Lakers')
        self.assertEqual(v['Sumerian'], 6 * v['Ordinal'])
        self.assertEqual(v['Satanic'], v['Ordinal'] + 35 * 6)
        self.assertEqual(v['Ordinal'] + v['Reverse'], 27 * 6)

    def test_numbers_add_to_every_cipher(self):
        plain, with_number = gematria_features('ers'), gematria_features('76ers')
        for column in FEATURE_COLUMNS:
            self.assertEqual(with_number[column], plain[column] + 76)

    def test_frame_has_training_columns(self):
        frame = feature_frame('Lakers', 'Celtics')
        self.assertEqual(list(frame.columns), FEATURE_COLUMNS)
        self.assertEqual(len(frame), 2)


class JohnModelTests(SimpleTestCase):
    def test_all_four_models_load(self):
        for name in ['lasso', 'xgboost', 'linear', 'model4']:
            self.assertTrue(model_loader.is_model_loaded(name), name)

    def test_linear_model_learned_sumerian(self):
        # Sumerian is 6 x Ordinal, so the linear model should be almost exact
        values = gematria_features('Boston Celtics')
        pred = model_loader.predict('linear', feature_frame('Boston Celtics'))[0]
        self.assertAlmostEqual(pred, values['Sumerian'], delta=1)

    def test_models_vote_for_higher_value(self):
        frame = feature_frame('Lakers', 'Celtics')
        result, raw = ensemble_predictor.predict(frame, 'Lakers', 'Celtics')
        for name in ['lasso', 'xgboost', 'linear', 'model4']:
            higher = 'Lakers' if raw[name] > raw[f'{name}_team2'] else 'Celtics'
            self.assertEqual(result.model_votes[name].team_name, higher)

    def test_l_from_linear(self):
        self.assertAlmostEqual(l_from_linear(556), math.log(556))
        self.assertEqual(l_from_linear(0), DEFAULT_L)
        self.assertEqual(l_from_linear(None), DEFAULT_L)
        self.assertEqual(l_from_linear(396, 'raw'), 396)

import math
"""
Tests for database-backed prediction tracking: logging, outcomes
(totals, winners, blowouts), ESPN outcome sync, the /api/predict/
logging fix and the chatbot's pattern context.
"""
import json
import tempfile
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.predictions.models import TrackedPrediction, TrackerState
from apps.predictions.pattern_recognition import PatternTracker, pattern_tracker


class FakeScraper:
    def __init__(self, games):
        self.games = games
        self.calls = []

    def get_scores(self, sport, date_str=None):
        self.calls.append((sport, date_str))
        return self.games


@override_settings(OUTCOME_AUTO_SYNC=False)
class TrackerStorageTests(TestCase):
    def test_prediction_is_saved_in_database(self):
        entry = pattern_tracker.log_prediction(
            sport='NBA', day=13, predicted_total=210.0, linear_output=6.5,
            game_date='2026-12-13', team1='Lakers', team2='Celtics', predicted_winner='Lakers',
        )
        self.assertEqual(TrackedPrediction.objects.count(), 1)
        # A fresh tracker (new worker or restart) sees the same data
        self.assertEqual(PatternTracker().predictions[0]['id'], entry['id'])
        self.assertEqual(entry['teams'], 'Lakers vs Celtics')

    def test_same_matchup_same_day_is_not_duplicated(self):
        for total in (200.0, 205.0):
            pattern_tracker.log_prediction(
                sport='NBA', day=13, predicted_total=total, linear_output=6.5,
                game_date='2026-12-13', team1='Lakers', team2='Celtics',
            )
        self.assertEqual(TrackedPrediction.objects.count(), 1)
        self.assertEqual(TrackedPrediction.objects.get().predicted_total, 205.0)

    def test_outcome_records_winner_margin_and_blowout(self):
        entry = pattern_tracker.log_prediction(
            sport='NBA', day=13, predicted_total=210.0, linear_output=6.5,
            game_date='2026-12-13', team1='Lakers', team2='Celtics', predicted_winner='Lakers',
        )
        factor_before = pattern_tracker.adjustment_factor
        self.assertTrue(pattern_tracker.record_outcome(entry['id'], 230, score1=125, score2=105))

        p = TrackedPrediction.objects.get(id=entry['id'])
        self.assertEqual(p.actual_winner, 'Lakers')
        self.assertEqual(p.margin, 20)
        self.assertTrue(p.is_blowout)
        self.assertTrue(p.winner_correct)
        self.assertTrue(p.was_correct)  # 210 vs 230 is within 15%
        self.assertGreater(pattern_tracker.adjustment_factor, factor_before)

        # Correcting the outcome later does not move the factor a second time
        factor_after = pattern_tracker.adjustment_factor
        pattern_tracker.record_outcome(entry['id'], 231, score1=126, score2=105)
        self.assertAlmostEqual(pattern_tracker.adjustment_factor, factor_after)

    def test_stats_include_wins_and_blowouts(self):
        for i, (s1, s2) in enumerate([(120, 100), (101, 99), (90, 110)]):
            e = pattern_tracker.log_prediction(
                sport='NBA', day=10 + i, predicted_total=210.0, linear_output=6.5,
                game_date=f'2026-12-{10 + i}', team1='Lakers', team2='Celtics', predicted_winner='Lakers',
            )
            pattern_tracker.record_outcome(e['id'], s1 + s2, score1=s1, score2=s2)

        stats = pattern_tracker.get_accuracy_stats()
        self.assertEqual(stats['total_predictions'], 3)
        self.assertEqual(stats['winner_picks'], {'wins': 2, 'losses': 1, 'accuracy': stats['winner_picks']['accuracy']})
        self.assertEqual(stats['blowouts']['count'], 2)
        self.assertEqual(stats['last_recorded_game'], '2026-12-12')

        types = {p['type'] for p in pattern_tracker.detect_patterns()}
        self.assertIn('winner_accuracy', types)
        self.assertIn('blowout_rate', types)

    def test_legacy_json_import_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / 'log.json'
            adj = Path(d) / 'adj.json'
            log.write_text(json.dumps([
                {'id': 1, 'sport': 'NBA', 'day_of_month': 28, 'game_date': '2026-03-28',
                 'predicted_total': 100.6, 'linear_output': 6.32, 'base_number': 11,
                 'date_digit_sum': 21, 'actual_total': 160, 'was_correct': False, 'error': 59.4},
                {'id': 2, 'sport': 'NBA', 'day_of_month': 28, 'game_date': '2026-03-28',
                 'predicted_total': 100.6, 'linear_output': 6.32},
            ]))
            adj.write_text(json.dumps({'adjustment_factor': 1.0983, 'correction_history': [0.59]}))

            self.assertEqual(pattern_tracker.import_legacy_json(log, adj), 2)
            self.assertEqual(pattern_tracker.import_legacy_json(log, adj), 0)
        self.assertEqual(TrackedPrediction.objects.count(), 2)
        self.assertAlmostEqual(pattern_tracker.adjustment_factor, 1.0983)


@override_settings(OUTCOME_AUTO_SYNC=False)
class OutcomeSyncTests(TestCase):
    def test_final_scores_are_recorded_and_team_order_matched(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        e = pattern_tracker.log_prediction(
            sport='NBA', day=yesterday.day, predicted_total=210.0, linear_output=6.5,
            game_date=yesterday, team1='Lakers', team2='Celtics', predicted_winner='Celtics',
        )
        # ESPN lists away team first: Celtics at Lakers
        scraper = FakeScraper([
            {'team1': 'Boston Celtics', 'team2': 'Los Angeles Lakers', 'score1': '118', 'score2': '99',
             'status': 'Final', 'completed': True},
        ])
        result = pattern_tracker.sync_outcomes(force=True, scraper=scraper)

        self.assertEqual(result['recorded'], 1)
        p = TrackedPrediction.objects.get(id=e['id'])
        self.assertEqual((p.score1, p.score2), (99, 118))  # lined up with Lakers vs Celtics
        self.assertEqual(p.actual_total, 217)
        self.assertEqual(p.actual_winner, 'Celtics')
        self.assertTrue(p.winner_correct)
        self.assertTrue(p.is_blowout)
        self.assertEqual(p.outcome_source, 'espn')

    def test_games_in_progress_are_left_pending(self):
        today = timezone.localdate()
        pattern_tracker.log_prediction(
            sport='NBA', day=today.day, predicted_total=210.0, linear_output=6.5,
            game_date=today, team1='Lakers', team2='Celtics',
        )
        scraper = FakeScraper([
            {'team1': 'Boston Celtics', 'team2': 'Los Angeles Lakers', 'score1': '50', 'score2': '48',
             'status': 'Q2 5:00', 'completed': False},
        ])
        self.assertEqual(pattern_tracker.sync_outcomes(force=True, scraper=scraper)['recorded'], 0)
        self.assertIsNone(TrackedPrediction.objects.get().actual_total)

    def test_sync_is_throttled(self):
        scraper = FakeScraper([])
        pattern_tracker.sync_outcomes(force=True, scraper=scraper)
        with override_settings(OUTCOME_AUTO_SYNC=True):
            self.assertTrue(pattern_tracker.sync_outcomes(scraper=scraper)['skipped'])


def _fake_ml(team1, team2, sport):
    return (
        SimpleNamespace(linear_prediction=math.exp(7.0)),
        {'predicted_winner': team1, 'confidence': 0.62, 'signal': 'BULLISH',
         'model_consensus': '3/4', 'recommendation': 'BET'},
    )


@override_settings(OUTCOME_AUTO_SYNC=False)
class UnifiedPredictLoggingTests(TestCase):
    @mock.patch('apps.predictions.news_scraper.news_scraper.analyze_headlines', return_value={})
    @mock.patch('apps.predictions.sports_scraper.sports_scraper.get_scores', return_value=[])
    @mock.patch('apps.predictions.views.PredictionService.create_prediction', side_effect=_fake_ml)
    def test_predict_saves_prediction_with_adjusted_l(self, *_):
        state = TrackerState.get()
        state.adjustment_factor = 1.1
        state.save()

        resp = APIClient().post('/api/predict/', {
            'team1': 'Lakers', 'team2': 'Celtics', 'sport': 'NBA',
            'day_of_month': 13, 'game_date': '2026-12-13',
        }, format='json')

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data['pattern_saved'])
        self.assertAlmostEqual(resp.data['loss_adjustment']['linear_output_adjusted'], 7.7)
        p = TrackedPrediction.objects.get()
        self.assertEqual((p.team1, p.team2, p.predicted_winner), ('Lakers', 'Celtics', 'Lakers'))
        self.assertEqual(p.game_date, date(2026, 12, 13))
        self.assertAlmostEqual(p.linear_output_raw, 7.0)
        self.assertAlmostEqual(p.linear_output, 7.7)
        self.assertEqual(resp.data['prediction_id'], p.id)

    def test_accuracy_endpoint_reports_wins_and_blowouts(self):
        resp = APIClient().get('/api/accuracy/')
        self.assertEqual(resp.status_code, 200)
        for key in ('total', 'total_predictions', 'winner_picks', 'blowouts', 'adjustment_factor'):
            self.assertIn(key, resp.data)

    def test_record_outcome_endpoint_accepts_scores(self):
        e = pattern_tracker.log_prediction(
            sport='NBA', day=13, predicted_total=210.0, linear_output=6.5,
            game_date='2026-12-13', team1='Lakers', team2='Celtics', predicted_winner='Lakers',
        )
        resp = APIClient().post('/api/outcomes/', {
            'prediction_id': e['id'], 'actual_total': 205, 'score1': 100, 'score2': 105,
        }, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(TrackedPrediction.objects.get().winner_correct)


@override_settings(OUTCOME_AUTO_SYNC=False)
class ChatbotContextTests(TestCase):
    @mock.patch('apps.predictions.sports_scraper.sports_scraper.get_scores', return_value=[])
    @mock.patch('apps.predictions.services.PredictionService.create_prediction', side_effect=_fake_ml)
    def test_matchup_uses_ml_prediction_and_is_tracked(self, *_):
        from apps.bot.views import _build_live_context
        ctx = _build_live_context('Lakers vs Celtics tonight, what should I bet?')
        self.assertIn('Predicted winner: Lakers', ctx)
        self.assertIn('raw model L 7.0', ctx)
        self.assertIn('TRACKED RESULTS', ctx)
        self.assertEqual(TrackedPrediction.objects.count(), 1)

    def test_pattern_question_no_longer_errors(self):
        from apps.bot.views import _build_live_context
        e = pattern_tracker.log_prediction(
            sport='NBA', day=13, predicted_total=210.0, linear_output=6.5,
            game_date='2026-12-12', team1='Lakers', team2='Celtics', predicted_winner='Lakers',
        )
        pattern_tracker.record_outcome(e['id'], 230, score1=125, score2=105)
        ctx = _build_live_context('show me the patterns and accuracy')
        self.assertIn('Winner picks: 1-0', ctx)
        self.assertIn('Blowouts: 1 of 1', ctx)

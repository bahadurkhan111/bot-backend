"""
Pattern Recognition & Loss-Aware Adjustment System

Tracks prediction outcomes, detects patterns, and adjusts
future predictions based on historical accuracy.

Key features:
- Logs every prediction in the database (survives restarts and redeploys)
- Records outcomes automatically from final ESPN scores: actual total,
  winner, margin and whether the game was a blowout
- Detects streaks (win/loss), day-of-month patterns, sport-specific accuracy,
  winner accuracy, blowout rates and team form
- Loss-aware adjustment: when predictions are wrong, adjusts the linear
  regression output (L) using a correction factor learned from errors
- Self-correcting: the adjustment factor converges as more data is collected

Storage used to be data/predictions/*.json inside the container. On a host
like Render the container disk is reset on every deploy, so the log always
went back to the copy committed in March. It now lives in the database
(TrackedPrediction / TrackerState); the old JSON is imported once by the
`import_prediction_log` management command.
"""
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from django.utils import timezone

logger = logging.getLogger(__name__)

# Legacy JSON storage (imported once into the database)
DATA_DIR = Path(__file__).parent.parent.parent / 'data' / 'predictions'
PREDICTIONS_FILE = DATA_DIR / 'prediction_log.json'
ADJUSTMENT_FILE = DATA_DIR / 'adjustment_state.json'

# Winning margin (points/goals/runs) at or above which a game counts as a blowout
BLOWOUT_MARGINS = {
    'NBA': 15,
    'WNBA': 15,
    'NCAA_BASKETBALL': 15,
    'NFL': 17,
    'NCAA_FOOTBALL': 21,
    'MLB': 5,
    'NHL': 3,
    'MLS': 3,
    'SOCCER': 3,
    'PREMIER_LEAGUE': 3,
    'LA_LIGA': 3,
    'SERIE_A': 3,
    'BUNDESLIGA': 3,
    'CHAMPIONS_LEAGUE': 3,
}
DEFAULT_BLOWOUT_MARGIN = 15

# How often outcomes are pulled automatically, and how far back
SYNC_INTERVAL = timedelta(minutes=30)
SYNC_LOOKBACK_DAYS = 14


def blowout_margin_for(sport: str) -> int:
    return BLOWOUT_MARGINS.get((sport or '').upper(), DEFAULT_BLOWOUT_MARGIN)


def _to_date(value) -> Optional[date]:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _team_matches(name: str, espn_name: str) -> bool:
    """'Lakers' matches 'Los Angeles Lakers'; both directions, case-insensitive."""
    a = (name or '').strip().lower()
    b = (espn_name or '').strip().lower()
    if not a or not b:
        return False
    return a in b or b in a


def _is_final(game: Dict) -> bool:
    if game.get('completed') is True:
        return True
    status = str(game.get('status', '')).lower()
    return status.startswith('final') or status in ('ft', 'aet', 'ft-pens', 'full time')


def _as_dict(p) -> Dict:
    """Same shape the JSON log used, plus the outcome fields."""
    return {
        'id': p.id,
        'timestamp': str(p.created_at),
        'sport': p.sport,
        'teams': f"{p.team1} vs {p.team2}" if p.team1 or p.team2 else None,
        'team1': p.team1,
        'team2': p.team2,
        'day_of_month': p.day_of_month,
        'game_date': p.game_date.isoformat() if p.game_date else None,
        'predicted_total': p.predicted_total,
        'linear_output': p.linear_output,
        'linear_output_raw': p.linear_output_raw,
        'base_number': p.base_number,
        'date_digit_sum': p.date_digit_sum,
        'predicted_winner': p.predicted_winner,
        'adjustment_applied': p.adjustment_applied,
        'actual_total': p.actual_total,
        'score1': p.score1,
        'score2': p.score2,
        'actual_winner': p.actual_winner,
        'margin': p.margin,
        'is_blowout': p.is_blowout,
        'winner_correct': p.winner_correct,
        'was_correct': p.was_correct,
        'error': p.error,
        'outcome_source': p.outcome_source,
    }


class PatternTracker:
    """
    Tracks predictions, detects patterns, and applies loss-aware adjustments.

    Every read goes to the database, so all gunicorn workers and every
    restart see the same history.
    """

    # ── storage helpers ──────────────────────────────────────────

    @staticmethod
    def _models():
        from .models import TrackedPrediction, TrackerState
        return TrackedPrediction, TrackerState

    @property
    def predictions(self) -> List[Dict]:
        TrackedPrediction, _ = self._models()
        return [_as_dict(p) for p in TrackedPrediction.objects.all()]

    @property
    def adjustment_factor(self) -> float:
        _, TrackerState = self._models()
        return TrackerState.get().adjustment_factor

    @property
    def correction_history(self) -> List[float]:
        _, TrackerState = self._models()
        return list(TrackerState.get().correction_history or [])

    # ── logging predictions ──────────────────────────────────────

    def log_prediction(
        self,
        sport: str,
        day: int,
        predicted_total: float,
        linear_output: float,
        base_number: int = 0,
        date_digit_sum: int = 0,
        game_date=None,
        actual_total: Optional[float] = None,
        teams: Optional[str] = None,
        team1: str = '',
        team2: str = '',
        predicted_winner: str = '',
        linear_output_raw: Optional[float] = None,
    ) -> Dict:
        """
        Log a prediction for pattern tracking.

        If the same matchup and date was already logged and has no outcome
        yet, that entry is updated instead of adding a duplicate (asking the
        chatbot about one game several times is still one prediction).
        """
        TrackedPrediction, _ = self._models()

        if teams and not (team1 or team2) and ' vs ' in teams:
            team1, team2 = [t.strip() for t in teams.split(' vs ', 1)]

        gd = _to_date(game_date)
        values = dict(
            day_of_month=int(day),
            predicted_total=float(predicted_total),
            linear_output=float(linear_output),
            linear_output_raw=float(linear_output_raw) if linear_output_raw is not None else None,
            base_number=int(base_number or 0),
            date_digit_sum=int(date_digit_sum or 0),
            predicted_winner=predicted_winner or '',
            adjustment_applied=self.adjustment_factor,
        )

        entry = None
        if team1 and team2 and gd:
            entry = (
                TrackedPrediction.objects
                .filter(sport=sport, team1__iexact=team1, team2__iexact=team2,
                        game_date=gd, actual_total__isnull=True)
                .order_by('-id').first()
            )
        if entry:
            for k, v in values.items():
                setattr(entry, k, v)
            entry.save()
        else:
            entry = TrackedPrediction.objects.create(
                sport=sport, team1=team1 or '', team2=team2 or '', game_date=gd, **values
            )

        logger.info(f"Logged prediction #{entry.id}: {sport} day={day} predicted={float(predicted_total):.2f}")

        if actual_total is not None:
            self.record_outcome(entry.id, actual_total)
            entry.refresh_from_db()
        return _as_dict(entry)

    # ── outcomes ─────────────────────────────────────────────────

    def record_outcome(
        self,
        prediction_id: int,
        actual_total: float,
        score1: Optional[int] = None,
        score2: Optional[int] = None,
        source: str = 'manual',
    ) -> bool:
        """
        Record the actual outcome for a prediction and update the adjustment factor.

        With both scores it also records the winner, the margin, whether it
        was a blowout and whether the predicted winner was right.
        """
        TrackedPrediction, _ = self._models()
        pred = TrackedPrediction.objects.filter(id=prediction_id).first()
        if not pred:
            return False

        actual_total = float(actual_total)
        first_outcome = pred.actual_total is None

        pred.actual_total = actual_total
        error = actual_total - pred.predicted_total
        pred.error = error
        # "Correct" total = within 15% of actual (unchanged rule)
        if actual_total > 0:
            pred.was_correct = abs(error) / actual_total < 0.15
        else:
            pred.was_correct = abs(error) < 10

        if score1 is not None and score2 is not None:
            pred.score1, pred.score2 = int(score1), int(score2)
            pred.margin = abs(pred.score1 - pred.score2)
            pred.is_blowout = pred.margin >= blowout_margin_for(pred.sport)
            if pred.score1 > pred.score2:
                pred.actual_winner = pred.team1
            elif pred.score2 > pred.score1:
                pred.actual_winner = pred.team2
            else:
                pred.actual_winner = 'TIE'
            if pred.predicted_winner and pred.actual_winner not in ('', 'TIE'):
                pred.winner_correct = _team_matches(pred.predicted_winner, pred.actual_winner)

        pred.outcome_source = source
        pred.outcome_recorded_at = timezone.now()
        pred.save()

        # Only learn from a game once, even if its outcome is corrected later
        if first_outcome:
            self._update_adjustment(error, pred.predicted_total)

        logger.info(
            f"Recorded outcome for prediction #{prediction_id}: "
            f"predicted={pred.predicted_total:.2f}, actual={actual_total:.2f}, "
            f"error={error:.2f}, correct={pred.was_correct}, blowout={pred.is_blowout}"
        )
        return True

    def sync_outcomes(self, force: bool = False, scraper=None) -> Dict:
        """
        Pull final scores from ESPN for pending predictions that have both
        teams and a game date (up to SYNC_LOOKBACK_DAYS back) and record them.

        Runs at most every SYNC_INTERVAL unless force=True.
        """
        from django.conf import settings
        if not force and not getattr(settings, 'OUTCOME_AUTO_SYNC', True):
            return {'skipped': True, 'recorded': 0, 'checked': 0}

        TrackedPrediction, TrackerState = self._models()
        state = TrackerState.get()
        now = timezone.now()
        if not force and state.last_outcome_sync and now - state.last_outcome_sync < SYNC_INTERVAL:
            return {'skipped': True, 'recorded': 0, 'checked': 0}

        state.last_outcome_sync = now
        state.save(update_fields=['last_outcome_sync', 'updated_at'])

        if scraper is None:
            from .sports_scraper import sports_scraper as scraper

        today = timezone.localdate()
        pending = (
            TrackedPrediction.objects
            .filter(actual_total__isnull=True, game_date__isnull=False,
                    game_date__lte=today, game_date__gte=today - timedelta(days=SYNC_LOOKBACK_DAYS))
            .exclude(team1='').exclude(team2='')
        )

        recorded, checked = 0, 0
        scores_cache: Dict = {}
        for pred in pending:
            checked += 1
            key = (pred.sport.upper(), pred.game_date.isoformat())
            if key not in scores_cache:
                try:
                    scores_cache[key] = scraper.get_scores(pred.sport, pred.game_date.isoformat()) or []
                except Exception as e:
                    logger.error(f"Outcome sync fetch failed for {key}: {e}")
                    scores_cache[key] = []
            game = self._find_game(pred.team1, pred.team2, scores_cache[key])
            if not game or not _is_final(game):
                continue
            try:
                s1, s2 = int(float(game['score1'])), int(float(game['score2']))
            except (TypeError, ValueError, KeyError):
                continue
            # Line the scores up with the teams as they were entered
            if _team_matches(pred.team1, game['team2']) and not _team_matches(pred.team1, game['team1']):
                s1, s2 = s2, s1
            if self.record_outcome(pred.id, s1 + s2, s1, s2, source='espn'):
                recorded += 1

        logger.info(f"Outcome sync: checked {checked}, recorded {recorded}")
        return {'skipped': False, 'recorded': recorded, 'checked': checked}

    @staticmethod
    def _find_game(team1: str, team2: str, games: List[Dict]) -> Optional[Dict]:
        for g in games:
            names = (g.get('team1', ''), g.get('team2', ''))
            t1_in = any(_team_matches(team1, n) for n in names)
            t2_in = any(_team_matches(team2, n) for n in names)
            if t1_in and t2_in:
                return g
        return None

    def _update_adjustment(self, error: float, predicted: float):
        """
        Update the loss-aware adjustment factor using exponential moving average.

        When predictions are consistently too high or too low, the adjustment
        factor shifts to compensate. Uses a learning rate that decreases
        as more data is collected (more confident adjustments over time).
        """
        if predicted == 0:
            return
        _, TrackerState = self._models()
        state = TrackerState.get()

        error_ratio = error / predicted
        history = list(state.correction_history or [])
        history.append(error_ratio)

        n = len(history)
        learning_rate = max(0.01, min(0.2, 1.0 / (n + 5)))

        factor = state.adjustment_factor * (1 + learning_rate * error_ratio)
        state.adjustment_factor = max(0.5, min(2.0, factor))
        state.correction_history = history[-100:]
        state.save()

        logger.info(
            f"Adjustment factor updated: {state.adjustment_factor:.4f} "
            f"(learning_rate={learning_rate:.4f}, error_ratio={error_ratio:.4f})"
        )

    def get_adjusted_prediction(self, raw_prediction: float) -> float:
        """Apply the loss-aware adjustment to a raw value (used on L)."""
        return raw_prediction * self.adjustment_factor

    # ── patterns ─────────────────────────────────────────────────

    def _completed(self):
        TrackedPrediction, _ = self._models()
        return list(TrackedPrediction.objects.filter(was_correct__isnull=False).order_by('id'))

    def detect_patterns(self) -> List[Dict]:
        """
        Analyze prediction history and detect patterns.

        Returns:
            List of detected pattern descriptions
        """
        patterns = []
        completed = self._completed()
        if len(completed) < 3:
            return patterns

        # Pattern 1: Day-of-month accuracy
        day_stats = defaultdict(lambda: {'correct': 0, 'total': 0})
        for p in completed:
            day_stats[p.day_of_month]['total'] += 1
            if p.was_correct:
                day_stats[p.day_of_month]['correct'] += 1
        for day, stats in day_stats.items():
            if stats['total'] >= 3:
                accuracy = stats['correct'] / stats['total'] * 100
                if accuracy >= 75:
                    patterns.append({
                        'type': 'day_strength',
                        'description': f"Day {day} is a strong prediction day ({accuracy:.0f}% accuracy, {stats['total']} games)",
                        'confidence': accuracy,
                        'day': day,
                    })
                elif accuracy <= 25:
                    patterns.append({
                        'type': 'day_weakness',
                        'description': f"Day {day} is weak for predictions ({accuracy:.0f}% accuracy) - consider extra caution",
                        'confidence': accuracy,
                        'day': day,
                    })

        # Pattern 2: Sport-specific accuracy
        sport_stats = defaultdict(lambda: {'correct': 0, 'total': 0, 'errors': []})
        for p in completed:
            s = sport_stats[p.sport]
            s['total'] += 1
            if p.was_correct:
                s['correct'] += 1
            if p.error is not None:
                s['errors'].append(p.error)
        for sport, stats in sport_stats.items():
            if stats['total'] >= 3:
                accuracy = stats['correct'] / stats['total'] * 100
                avg_error = sum(stats['errors']) / len(stats['errors']) if stats['errors'] else 0
                patterns.append({
                    'type': 'sport_accuracy',
                    'description': f"{sport}: {accuracy:.0f}% accuracy ({stats['total']} predictions, avg error: {avg_error:+.1f})",
                    'confidence': accuracy,
                    'sport': sport,
                    'avg_error': avg_error,
                })

        # Pattern 3: Streak detection
        recent = completed[-20:]
        if len(recent) >= 3:
            streak_type = recent[-1].was_correct
            streak_len = 1
            for p in reversed(recent[:-1]):
                if p.was_correct == streak_type:
                    streak_len += 1
                else:
                    break
            if streak_len >= 3:
                streak_word = "winning" if streak_type else "losing"
                patterns.append({
                    'type': 'streak',
                    'description': f"Current {streak_word} streak: {streak_len} predictions in a row",
                    'streak_length': streak_len,
                    'is_winning': streak_type,
                })

        # Pattern 4: Over/Under bias
        errors = [p.error for p in completed if p.error is not None]
        if len(errors) >= 5:
            avg_error = sum(errors) / len(errors)
            if avg_error > 5:
                patterns.append({
                    'type': 'bias',
                    'description': f"Predictions tend to be LOW by {avg_error:.1f} points on average - adjustment factor active",
                    'avg_error': avg_error,
                })
            elif avg_error < -5:
                patterns.append({
                    'type': 'bias',
                    'description': f"Predictions tend to be HIGH by {abs(avg_error):.1f} points on average - adjustment factor active",
                    'avg_error': avg_error,
                })

        # Pattern 5: Base number correlation
        base_stats = defaultdict(lambda: {'correct': 0, 'total': 0})
        for p in completed:
            base_stats[p.base_number]['total'] += 1
            if p.was_correct:
                base_stats[p.base_number]['correct'] += 1
        for bn, stats in base_stats.items():
            if stats['total'] >= 3:
                accuracy = stats['correct'] / stats['total'] * 100
                if accuracy >= 80:
                    patterns.append({
                        'type': 'base_number',
                        'description': f"Base Number {bn} correlates with high accuracy ({accuracy:.0f}%)",
                        'base_number': bn,
                    })

        # Pattern 6: Winner picks (did the predicted winner win?)
        picks = [p for p in completed if p.winner_correct is not None]
        if len(picks) >= 3:
            wins = sum(1 for p in picks if p.winner_correct)
            pct = wins / len(picks) * 100
            patterns.append({
                'type': 'winner_accuracy',
                'description': f"Winner picks: {wins}-{len(picks) - wins} ({pct:.0f}%)",
                'wins': wins,
                'losses': len(picks) - wins,
                'confidence': pct,
            })

        # Pattern 7: Blowout rate per sport, and how picks do in blowouts
        blow = defaultdict(lambda: {'games': 0, 'blowouts': 0, 'pick_right_in_blowout': 0, 'picks_in_blowout': 0})
        for p in completed:
            if p.is_blowout is None:
                continue
            b = blow[p.sport]
            b['games'] += 1
            if p.is_blowout:
                b['blowouts'] += 1
                if p.winner_correct is not None:
                    b['picks_in_blowout'] += 1
                    if p.winner_correct:
                        b['pick_right_in_blowout'] += 1
        for sport, b in blow.items():
            if b['games'] >= 3:
                rate = b['blowouts'] / b['games'] * 100
                desc = (f"{sport}: {b['blowouts']} of {b['games']} finished games were blowouts "
                        f"({rate:.0f}%, margin {blowout_margin_for(sport)}+)")
                if b['picks_in_blowout']:
                    desc += f"; winner pick right in {b['pick_right_in_blowout']} of {b['picks_in_blowout']} blowouts"
                patterns.append({
                    'type': 'blowout_rate',
                    'description': desc,
                    'sport': sport,
                    'blowouts': b['blowouts'],
                    'games': b['games'],
                    'rate': rate,
                })

        # Pattern 8: Team form from recorded results (last 5 games per team)
        team_results = defaultdict(list)
        for p in completed:
            if not p.actual_winner or p.actual_winner == 'TIE':
                continue
            for team in (p.team1, p.team2):
                if team:
                    team_results[(p.sport, team)].append(_team_matches(team, p.actual_winner))
        for (sport, team), results in team_results.items():
            last = results[-5:]
            if len(last) >= 3:
                w = sum(last)
                if w == len(last) or w == 0:
                    word = 'won' if w else 'lost'
                    patterns.append({
                        'type': 'team_form',
                        'description': f"{team} ({sport}) has {word} all of its last {len(last)} tracked games",
                        'sport': sport,
                        'team': team,
                        'wins': w,
                        'games': len(last),
                    })

        return patterns

    def get_patterns_summary(self) -> Dict:
        """Get a summary of all detected patterns."""
        TrackedPrediction, _ = self._models()
        completed = self._completed()
        correct = sum(1 for p in completed if p.was_correct)
        accuracy = (correct / len(completed) * 100) if completed else 0.0
        factor = self.adjustment_factor

        return {
            'total_predictions': TrackedPrediction.objects.count(),
            'completed': len(completed),
            'accuracy_rate': accuracy,
            'adjustment_factor': factor,
            'loss_adjustment_active': abs(factor - 1.0) > 0.01,
            'patterns': self.detect_patterns(),
        }

    def get_accuracy_stats(self) -> Dict:
        """Get detailed accuracy statistics."""
        TrackedPrediction, _ = self._models()
        total = TrackedPrediction.objects.count()
        completed = self._completed()
        correct = sum(1 for p in completed if p.was_correct)
        incorrect = len(completed) - correct

        sport_breakdown = defaultdict(lambda: {'correct': 0, 'total': 0})
        for p in completed:
            sport_breakdown[p.sport]['total'] += 1
            if p.was_correct:
                sport_breakdown[p.sport]['correct'] += 1
        by_sport = {
            sport: {
                'total': s['total'],
                'correct': s['correct'],
                'accuracy': (s['correct'] / s['total'] * 100) if s['total'] else 0,
            }
            for sport, s in sport_breakdown.items()
        }

        streak = "N/A"
        if completed:
            streak_type = completed[-1].was_correct
            streak_len = 1
            for p in reversed(completed[:-1]):
                if p.was_correct == streak_type:
                    streak_len += 1
                else:
                    break
            streak = f"{'W' if streak_type else 'L'}{streak_len}"

        picks = [p for p in completed if p.winner_correct is not None]
        pick_wins = sum(1 for p in picks if p.winner_correct)
        with_margin = [p for p in completed if p.is_blowout is not None]
        blowouts = sum(1 for p in with_margin if p.is_blowout)
        last_game = (
            TrackedPrediction.objects.filter(actual_total__isnull=False, game_date__isnull=False)
            .order_by('-game_date').values_list('game_date', flat=True).first()
        )

        return {
            'total': total,
            'total_predictions': total,
            'correct': correct,
            'incorrect': incorrect,
            'pending': total - len(completed),
            'accuracy': (correct / len(completed) * 100) if completed else 0.0,
            'by_sport': by_sport,
            'adjustment_factor': self.adjustment_factor,
            'streak': streak,
            'winner_picks': {
                'wins': pick_wins,
                'losses': len(picks) - pick_wins,
                'accuracy': (pick_wins / len(picks) * 100) if picks else 0.0,
            },
            'blowouts': {
                'count': blowouts,
                'games_with_scores': len(with_margin),
                'rate': (blowouts / len(with_margin) * 100) if with_margin else 0.0,
            },
            'last_recorded_game': last_game.isoformat() if last_game else None,
        }

    # ── legacy import ────────────────────────────────────────────

    def import_legacy_json(self, predictions_file: Path = PREDICTIONS_FILE,
                           adjustment_file: Path = ADJUSTMENT_FILE) -> int:
        """Copy the old JSON log into the database once (idempotent by legacy id)."""
        TrackedPrediction, TrackerState = self._models()
        imported = 0
        if predictions_file.exists():
            try:
                rows = json.loads(predictions_file.read_text())
            except Exception as e:
                logger.error(f"Could not read legacy prediction log: {e}")
                rows = []
            for row in rows:
                legacy_id = row.get('id')
                if legacy_id is None or TrackedPrediction.objects.filter(legacy_id=legacy_id).exists():
                    continue
                team1 = team2 = ''
                if row.get('teams') and ' vs ' in str(row['teams']):
                    team1, team2 = [t.strip() for t in str(row['teams']).split(' vs ', 1)]
                TrackedPrediction.objects.create(
                    legacy_id=legacy_id,
                    sport=row.get('sport') or 'NBA',
                    team1=team1, team2=team2,
                    game_date=_to_date(row.get('game_date')),
                    day_of_month=int(row.get('day_of_month') or 0),
                    predicted_total=float(row.get('predicted_total') or 0),
                    linear_output=float(row.get('linear_output') or 0),
                    base_number=int(row.get('base_number') or 0),
                    date_digit_sum=int(row.get('date_digit_sum') or 0),
                    adjustment_applied=float(row.get('adjustment_applied') or 1.0),
                    actual_total=row.get('actual_total'),
                    was_correct=row.get('was_correct'),
                    error=row.get('error'),
                    outcome_source='legacy' if row.get('actual_total') is not None else '',
                )
                imported += 1

        state = TrackerState.get()
        if imported and adjustment_file.exists() and not state.correction_history:
            try:
                saved = json.loads(adjustment_file.read_text())
                state.adjustment_factor = float(saved.get('adjustment_factor', 1.0))
                state.correction_history = saved.get('correction_history', [])[-100:]
                state.save()
            except Exception as e:
                logger.error(f"Could not read legacy adjustment state: {e}")
        return imported


# Global instance (holds no data itself; everything is read from the database)
pattern_tracker = PatternTracker()

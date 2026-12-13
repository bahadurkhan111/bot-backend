"""
Record final scores (total, winner, margin, blowout) for pending predictions.

Run it on a schedule (e.g. a Render cron job) or by hand:
    python manage.py sync_outcomes
"""
from django.core.management.base import BaseCommand

from apps.predictions.pattern_recognition import pattern_tracker


class Command(BaseCommand):
    help = "Pull final ESPN scores for pending predictions and update accuracy, wins and blowouts."

    def handle(self, *args, **options):
        result = pattern_tracker.sync_outcomes(force=True)
        stats = pattern_tracker.get_accuracy_stats()
        self.stdout.write(
            f"Checked {result['checked']} pending prediction(s), recorded {result['recorded']} outcome(s). "
            f"Totals {stats['correct']}-{stats['incorrect']}, winner picks "
            f"{stats['winner_picks']['wins']}-{stats['winner_picks']['losses']}, "
            f"blowouts {stats['blowouts']['count']}, adjustment factor {stats['adjustment_factor']:.4f}."
        )

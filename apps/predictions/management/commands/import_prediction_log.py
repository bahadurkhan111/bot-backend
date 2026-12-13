"""
Copy the old JSON prediction log (data/predictions/*.json) into the database.

Safe to run on every start: entries already imported are skipped.
"""
from django.core.management.base import BaseCommand

from apps.predictions.pattern_recognition import pattern_tracker


class Command(BaseCommand):
    help = "Import data/predictions/prediction_log.json into the prediction database (idempotent)."

    def handle(self, *args, **options):
        imported = pattern_tracker.import_legacy_json()
        self.stdout.write(f"Imported {imported} legacy prediction(s).")

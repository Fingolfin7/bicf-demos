from django.core.management.base import BaseCommand, CommandError

from staging.retention import KEYS, CleanupNotAllowed, cleanup


class Command(BaseCommand):
    help = ("Show how many records are past retention. Nothing changes unless you pass --apply, "
            "which deletes them (staging only). Prints counts only.")

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Delete the records (staging only).")

    def handle(self, *args, apply=False, **options):
        try:
            counts = cleanup(apply=apply)
        except CleanupNotAllowed as error:
            raise CommandError(str(error)) from None
        self.stdout.write("Deleted:" if apply else "Preview (nothing changed). Would delete:")
        for key in KEYS:
            self.stdout.write(f"  {key}: {counts[key]}")

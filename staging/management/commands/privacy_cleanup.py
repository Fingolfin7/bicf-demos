from django.core.management.base import BaseCommand, CommandError

from staging.retention import KEYS, CleanupNotAllowed, automatic_cleanup, cleanup


class Command(BaseCommand):
    help = ("Preview expiry counts by default. Use --apply for manual staging cleanup. "
            "The staging startup script uses --startup for its automatic check.")

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--apply", action="store_true", help="Delete the records (staging only).")
        group.add_argument("--startup", action="store_true",
                           help="Startup fallback: delete on the staging site only, otherwise do nothing.")

    def handle(self, *args, apply=False, startup=False, **options):
        if startup:
            counts = automatic_cleanup(startup=True)
            if counts is None:
                self.stdout.write("Startup retention skipped (not the staging site).")
                return
        else:
            try:
                counts = cleanup(apply=apply)
            except CleanupNotAllowed as error:
                raise CommandError(str(error)) from None
        self.stdout.write("Deleted:" if apply or startup else "Preview (nothing changed). Would delete:")
        for key in KEYS:
            self.stdout.write(f"  {key}: {counts[key]}")

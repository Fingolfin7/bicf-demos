import time

from django.core.management.base import BaseCommand

from events.notifications import run_scheduler


class Command(BaseCommand):
    help = "Expire waitlist offers, offer freed places, queue reminders and send pending emails."

    def add_arguments(self, parser):
        parser.add_argument("--loop", type=int, default=0, metavar="SECONDS",
                            help="Keep running, sleeping this many seconds between ticks.")

    def handle(self, *args, loop=0, **options):
        while True:
            stats = run_scheduler()
            self.stdout.write(" ".join(f"{k}={v}" for k, v in stats.items()))
            if not loop:
                break
            time.sleep(loop)

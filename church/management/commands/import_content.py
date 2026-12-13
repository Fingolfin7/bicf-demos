from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from church.importer import Importer


class Command(BaseCommand):
    help = ("Import the Crossroads Markdown/YAML/JSON content and photos into Wagtail. Safe to repeat: "
            "pages and settings edited in the CMS are kept, deleted ones are not recreated.")

    def add_arguments(self, parser):
        base = Path(settings.BASE_DIR)
        parser.add_argument("--content", default=str(base / "src" / "content"), help="Folder with pages/, events/, groups/ …")
        parser.add_argument("--media", default=str(base / "public" / "media" / "bicf"), help="Folder with the .webp photos")
        parser.add_argument("--no-media", action="store_true", help="Don't import photos (reuse ones imported before)")
        parser.add_argument("--force", action="store_true", help="Overwrite objects even if they were edited in the CMS")

    def handle(self, *args, **opts):
        content = Path(opts["content"])
        if not content.is_dir():
            raise CommandError(f"No content folder at {content}")
        media = None if opts["no_media"] else opts["media"]
        report = Importer(content, media, force=opts["force"]).run()
        verbosity = opts.get("verbosity", 1)
        if verbosity > 1:
            for line in report.lines:
                self.stdout.write(line)
        summary = ", ".join(f"{n} {status}" for status, n in sorted(report.counts.items()))
        self.stdout.write(self.style.SUCCESS(f"Import finished: {summary or 'nothing to do'}"))
        kept = [line for line in report.lines if line.startswith("kept")]
        if kept and verbosity <= 1:
            self.stdout.write("Kept (not overwritten):")
            for line in kept:
                self.stdout.write(f"  {line}")

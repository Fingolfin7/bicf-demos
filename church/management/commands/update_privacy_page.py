"""Replace the old "use fictional details" privacy page with the current text, once.

A page that no longer contains the old instruction, for instance because somebody edited it, is left alone.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from church.importer import body_stream, digest, read_frontmatter
from church.models import ImportRecord, StandardPage

OLD = "ending in @example.test"


class Command(BaseCommand):
    help = "Update the privacy page if it still tells people to use made-up details."

    @transaction.atomic
    def handle(self, *args, **opts):
        page = StandardPage.objects.filter(slug="privacy").first()
        if page is None or OLD not in str(page.body.raw_data):
            self.stdout.write("Privacy page: nothing to update.")
            return
        front, body, text = read_frontmatter(Path(settings.BASE_DIR) / "src/content/pages/privacy.md")
        page = page.get_latest_revision_as_object()
        if OLD not in str(page.body.raw_data):
            self.stdout.write("Privacy page: somebody is editing it, so it was left alone.")
            return
        page.summary, page.body = front["summary"], body_stream(body)
        revision = page.save_revision()
        revision.publish()
        ImportRecord.objects.filter(key="page:privacy").update(revision_id=revision.pk, source_hash=digest(text))
        self.stdout.write("Privacy page: updated.")

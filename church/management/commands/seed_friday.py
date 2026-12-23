from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from church.importer import Importer, stream
from church.models import ImportRecord, NewsletterPage, ThoughtIndexPage
from church.queries import prague_today


class Command(BaseCommand):
    help = "Add one illustrative public Friday issue to the populated preview, once."

    @transaction.atomic
    def handle(self, *args, **kwargs):
        if settings.HOST != "bicf-staging.onrender.com" and not settings.DEBUG:
            return
        key = "newsletter:sample-friday"
        parent = ThoughtIndexPage.objects.live().public().first()
        if not parent or ImportRecord.objects.filter(key=key).exists() or NewsletterPage.objects.exists():
            return
        today = prague_today()
        friday = today - timedelta(days=(today.weekday() - 4) % 7)
        Importer(settings.BASE_DIR).sync_page(key, parent, NewsletterPage, "sample-friday", {
            "title": "Friday notes · Sample issue", "date": friday, "author": "BICF demo",
            "excerpt": "A seat for someone new, a group to try and a look at the week ahead.",
            "body": stream(
                ("paragraph", "<h2>Make room this Sunday</h2><p>Think back to your first Sunday in Brno. "
                 "Who helped you find a seat, or introduced you to a friend? This weekend, try arriving ten "
                 "minutes early and doing the same for someone else.</p><h2>Beyond Sunday</h2>"
                 "<p>If you’re looking for a smaller gathering, take a look at the weekly groups. "
                 "Check the meeting details with the host before heading out.</p>"),
                ("button", {"label": "Explore groups", "url": "/app/groups/", "style": ""}),
                ("link_card", {"title": "From the BICF archive", "url": "https://www.bicf.cz/current-thoughts/",
                               "description": "Reflections on reading Scripture, prayer and community."}),
                ("paragraph", "<p><i>This sample demonstrates the Friday newsletter format. "
                 "For confirmed dates, check with the organizers.</i></p>"),
            ),
        }, [key])

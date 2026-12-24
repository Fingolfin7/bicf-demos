from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from wagtail.models import PageViewRestriction

from church.models import HomePage, NewsletterPage, ThoughtPage
from events.tests.helpers import make_event
from church.tests.utils import make_site_tree, stream
from . import mail
from .models import Announcement


@override_settings(STAGING=True)
class ReadingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.index = make_site_tree()["thoughts"]
        call_command("setup_church_roles", stdout=StringIO())
        cls.editor = User.objects.create_user(username="writer")
        cls.editor.groups.add(Group.objects.get(name="Editors"))

    def test_editor_and_draft_workflow(self):
        desk = reverse("reading_desk")
        self.assertEqual(self.client.get(desk).status_code, 302)
        self.client.force_login(self.editor)
        self.assertContains(self.client.get(desk), "New Friday newsletter")
        for model in (NewsletterPage, ThoughtPage):
            add = reverse("wagtailadmin_pages:add", args=["church", model._meta.model_name, self.index.pk])
            form = self.client.get(add)
            self.assertContains(form, "Link preview")
            self.assertContains(form, "Photo")
        issue = NewsletterPage(title="This Friday", slug="friday", author="Editor", excerpt="This week",
                               body=stream(("paragraph", "<h2>Church news</h2>"),
                                           ("link_card", {"url": "https://example.org/", "title": "Open story"})),
                               live=False)
        self.index.add_child(instance=issue)
        draft = issue.save_revision(user=self.editor)
        url = reverse("bulletin:story", args=[issue.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get("/app/read/"), "This Friday")
        self.assertContains(self.client.get(reverse("wagtailadmin_pages:view_draft", args=[issue.pk])), "Open story")
        draft.publish(user=self.editor)
        self.client.logout()
        self.assertContains(self.client.get("/app/read/?type=newsletters"), "This Friday")
        self.assertNotContains(self.client.get("/app/read/?type=articles"), "This Friday")
        self.assertContains(self.client.get(url), "https://example.org/")
        self.assertContains(self.client.get("/app/"), "This Friday")
        Announcement.objects.create(title="New newsletter", message="Read this", reading=issue)
        self.assertContains(self.client.get("/app/updates/"), url)
        PageViewRestriction.objects.create(page=issue, restriction_type="login")
        self.assertEqual(self.client.get(url).status_code, 404)
        for path in ("/app/", "/app/read/", "/app/updates/"):
            self.assertNotContains(self.client.get(path), "This Friday")

    @override_settings(HOST="bicf-staging.onrender.com", EVENTS_LIVE_EMAIL=True, BREVO_API_KEY="mock",
                       BREVO_SENDER_EMAIL="sender@church-member.cz")
    def test_sample_newsletter_and_independent_preferences(self):
        call_command("seed_friday")
        call_command("seed_friday")
        issue = NewsletterPage.objects.get()
        mail.subscribe("ana@church-member.cz", {"newsletters": True})
        with patch("bulletin.mail.notifications.get_backend") as backend:
            self.assertEqual(mail.deliver(Announcement.objects.create(title="News", message="Test")), "No subscribers")
            result = mail.deliver(Announcement.objects.create(title="Weekly", message="Test", reading=issue))
            self.assertEqual(result, "1 sent")
            self.assertIn(f"/app/read/{issue.pk}/", backend.return_value.send_live.call_args.args[0].text)
        self.assertEqual(self.client.get(issue.url).status_code, 200)

    def test_social_links_and_appearance(self):
        self.assertContains(self.client.get("/"), 'class="app-install-link" href="/install/"')
        self.assertContains(self.client.get("/install/"), 'class="app-install-link" href="/app/"')
        for path in ("/", "/app/"):
            page = self.client.get(path)
            for url in ("youtube.com/@bICFBRNO", "instagram.com/bicf_brno/", "facebook.com/BrnoInternationalChristianFellowship"):
                self.assertContains(page, url)
        self.assertContains(self.client.get("/app/details/"), 'value="dark"')

    def test_only_app_pages_and_app_signups_load_theme_preferences(self):
        event, _ = make_event(title="Sample lunch")
        signup = f"/signup/{event.slug}/"
        for path in ("/", "/install/", signup):
            page = self.client.get(path)
            self.assertNotContains(page, "/static/js/theme.js")
            self.assertNotContains(page, "/static/pwa/theme.css")
        for path in ("/app/", "/app/details/", signup + "?app=1"):
            page = self.client.get(path)
            self.assertContains(page, "/static/js/theme.js")
            self.assertContains(page, "/static/pwa/theme.css")

    def test_manual_highlights_preview_publish_restrict_and_hide(self):
        self.client.force_login(self.editor)
        home = HomePage.objects.get()
        edit = reverse("wagtailadmin_pages:edit", args=[home.pk])
        self.assertRedirects(self.client.get("/admin/app-highlights/"), edit + "#tab-app_highlights",
                             fetch_redirect_response=False)
        self.assertContains(self.client.get(edit), 'id="tab-app_highlights"')
        article = ThoughtPage.objects.get()
        event, _ = make_event(title="Sample lunch")
        home.highlight_mode = "manual"
        home.highlights = stream(("page", {"page": article.pk, "cover": {}}),
                                 ("sheet", {"signup": event.slug, "cover": {}}))
        draft = home.save_revision(user=self.editor)
        self.assertEqual(self.client.get("/app/").context["cards"][0]["title"], "Carols by candlelight")
        request = self.client.get("/app/").wsgi_request
        preview = draft.as_object().serve_preview(request, "app")
        self.assertEqual([card["title"] for card in preview.context_data["cards"]], [article.title, "Sample lunch"])
        draft.publish(user=self.editor)
        self.assertEqual(len(self.client.get("/app/").context["cards"]), 2)
        PageViewRestriction.objects.create(page=article, restriction_type="login")
        self.assertEqual(len(self.client.get("/app/").context["cards"]), 1)
        event.is_published = False
        event.save()
        self.assertNotContains(self.client.get("/app/"), 'class="slides"')
        home.refresh_from_db()
        home.highlight_mode = "hidden"
        home.save_revision().publish()
        self.assertNotContains(self.client.get("/app/"), 'class="slides"')

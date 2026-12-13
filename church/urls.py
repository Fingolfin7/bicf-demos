"""Church URLs, included before Wagtail's catch-all.

Every public Crossroads page (home, visit, week, thoughts, ministry pages,
event listings, the contact form and prayer box) is a Wagtail page, so it
is served and previewed by Wagtail. Nothing needs a separate route today;
the list stays here so the include in bicf/urls.py is stable.
"""

app_name = "church"
urlpatterns = []

from django.urls import path

from . import views

app_name = "events"

urlpatterns = [
    # Token routes come first so "cancel"/"offer" are never treated as event slugs.
    path("signup/cancel/<str:token>/", views.cancel, name="cancel"),
    path("signup/offer/<str:token>/", views.offer, name="offer"),
    path("signup/<slug:slug>/", views.signup, name="signup"),
    path("signup/<slug:slug>/thanks/", views.thanks, name="thanks"),
    path("signup/<slug:slug>/calendar.ics", views.calendar, name="calendar"),
    path("signup/<slug:slug>/availability.json", views.availability, name="availability"),
    path("organizer/events/", views.organizer_events, name="organizer_events"),
    path("organizer/events/<slug:slug>/", views.organizer_event, name="organizer_event"),
    path("organizer/events/<slug:slug>/retry/", views.organizer_retry, name="organizer_retry"),
    path("organizer/events/<slug:slug>/export.<str:fmt>", views.organizer_export, name="organizer_export"),
]

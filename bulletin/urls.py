from django.urls import path

from . import views

app_name = "bulletin"
urlpatterns = [
    path("", views.home, name="home"),
    path("calendar/", views.calendar, name="calendar"),
    path("groups/", views.groups, name="groups"),
    path("updates/", views.updates, name="updates"),
    path("read/", views.reading, name="reading"),
    path("read/<int:pk>/", views.story, name="story"),
    path("details/", views.details, name="details"),
    path("confirm/<str:token>/", views.confirm, name="confirm"),
    path("unsubscribe/<uuid:token>/", views.unsubscribe, name="unsubscribe"),
    path("latest/", views.latest, name="latest"),
    path("device/", views.device, name="device"),
]

"""Settings for recording: the screens look as they do live, but no email or phone alert can leave this computer."""
import pywebpush

from bicf.settings import *  # noqa: F403
from events import conf

pywebpush.webpush = lambda **_: None  # bulletin.push imports this later
conf.delivers_to = lambda address: True  # the made-up people use example.test
EVENTS_LIVE_EMAIL = True
BREVO_API_KEY = "not-a-key"
BREVO_SENDER_EMAIL = "bicf@example.test"
EVENTS_EMAIL_BACKEND = "film.Mail"


def Mail():
    from events.notifications import BrevoBackend

    backend = BrevoBackend(BREVO_API_KEY, BREVO_SENDER_EMAIL, "BICF")
    backend._post = lambda data: "filmed"
    return backend

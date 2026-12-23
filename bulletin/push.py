"""Web Push for public notices. A single background worker suits the staging audience."""
import base64
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor

import requests
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.db import connections
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush

from .models import Announcement, Device, PushKey

executor = ThreadPoolExecutor(max_workers=1)
# Only browser push services. Never follow redirects from a submitted URL.
ENDPOINT = re.compile(
    r"https://(?:fcm\.googleapis\.com/(?:fcm|wp)/send|updates\.push\.services\.mozilla\.com/wpush/v[12]"
    r"|(?:[a-z0-9-]+\.)?push\.apple\.com|(?:[a-z0-9-]+\.)*notify\.windows\.com)/[A-Za-z0-9_:/=.?&%+-]+"
)


class PushSession(requests.Session):
    def post(self, url, **kwargs):
        return super().post(url, allow_redirects=False, **kwargs)


def signing_key():
    # Keep one random application key across Render restarts. Store only its
    # encrypted PEM in the database, separate from the deployment secret.
    secret = hashlib.sha256(b"bicf-push-key:" + settings.SECRET_KEY.encode()).digest()
    box = Fernet(base64.urlsafe_b64encode(secret))

    def generate():
        key = Vapid02()
        key.generate_keys()
        return box.encrypt(key.private_pem())

    row, _ = PushKey.objects.get_or_create(pk=1, defaults={"encrypted": generate})
    return Vapid02.from_pem(box.decrypt(bytes(row.encrypted)))


def public_key():
    raw = signing_key().public_key.public_bytes(serialization.Encoding.X962,
                                                serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def validate_subscription(data):
    endpoint = data["endpoint"]
    if not isinstance(endpoint, str) or len(endpoint) > 1500 or not ENDPOINT.fullmatch(endpoint):
        raise ValueError
    keys = {}
    for name, length in (("auth", 16), ("p256dh", 65)):
        value = data["keys"][name]
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,90}={0,2}", value):
            raise ValueError
        raw = base64.urlsafe_b64decode(value + "===")
        if len(raw) != length:
            raise ValueError
        if name == "p256dh":
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        keys[name] = value
    return endpoint, keys


def broadcast(pk):
    notices = Announcement.objects.filter(pk=pk)
    try:
        notice = notices.get()
        payload = json.dumps({"id": pk, "title": notice.title, "body": notice.message}, ensure_ascii=False)
        key = signing_key()
        accepted = failed = expired = 0
        with PushSession() as session:
            for device in Device.objects.filter(updated__lte=notice.published).iterator(chunk_size=50):
                try:
                    endpoint, keys = validate_subscription(vars(device))
                    webpush(subscription_info={"endpoint": endpoint, "keys": keys}, data=payload,
                            vapid_private_key=key, vapid_claims={"sub": "https://" + settings.HOST},
                            ttl=86400, timeout=6, requests_session=session)
                except WebPushException as error:
                    if getattr(error.response, "status_code", None) in (404, 410):
                        Device.objects.filter(pk=device.pk, updated=device.updated).delete()
                        expired += 1
                    else:
                        failed += 1
                except (requests.RequestException, ValueError, TypeError, KeyError):
                    failed += 1
                else:
                    accepted += 1
        notices.update(delivery=f"{accepted} accepted, {failed} failed, {expired} expired")
    except Exception:
        # Provider exceptions may contain a private endpoint or response.
        notices.update(delivery="Interrupted. Check the push configuration before sending another notice.")
    finally:
        connections.close_all()

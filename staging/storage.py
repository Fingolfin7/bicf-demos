from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.db import IntegrityError, transaction
from django.db.models.functions import Length
from django.utils.encoding import filepath_to_uri

from .models import Upload


class DatabaseStorage(Storage):
    def _open(self, name, mode="rb"):
        if mode not in ("r", "rb"):
            raise ValueError("Use save() to write uploads")
        try:
            return ContentFile(bytes(Upload.objects.get(pk=name).data), name=name)
        except Upload.DoesNotExist as exc:
            raise FileNotFoundError(name) from exc

    def _save(self, name, content):
        data = b"".join(content.chunks())
        if len(data) > 10 * 1024 * 1024:
            raise ValueError("Upload exceeds 10 MiB")
        for _ in range(3):
            try:
                with transaction.atomic():
                    Upload.objects.create(name=name, data=data)
                return name
            except IntegrityError:
                name = self.get_available_name(name)
        raise FileExistsError(name)

    def exists(self, name):
        return Upload.objects.filter(pk=name).exists()

    def delete(self, name):
        Upload.objects.filter(pk=name).delete()

    def size(self, name):
        return Upload.objects.filter(pk=name).values_list(Length("data"), flat=True).get()

    def get_modified_time(self, name):
        return Upload.objects.values_list("created", flat=True).get(pk=name)

    def url(self, name):
        return settings.MEDIA_URL + filepath_to_uri(name)


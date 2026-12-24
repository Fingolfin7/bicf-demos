"""Photos straight from a phone: big files and iPhone HEIC are accepted, then shrunk before they are saved.

Saving also drops the hidden details phones add, such as where a photo was taken.
"""
from io import BytesIO
from pathlib import PurePath
from threading import Lock

from django import forms
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageCms, ImageOps
from wagtail.images.forms import BaseImageForm

LONGEST_SIDE = 2000  # pixels; pages show photos at 1200 or less
SMALL_ENOUGH = 1024 * 1024
MOST_PIXELS = 50_000_000
MOST_HEIC_PIXELS = 30_000_000  # HEIC can't be opened at a smaller size, and 48 megapixels would fill the server's memory
_one_at_a_time = Lock()  # a large photo needs a lot of memory while it is open


def _srgb(image, profile):
    """iPhone photos use wider colours that look dull in some browsers unless converted."""
    try:
        return ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(BytesIO(profile)),
                                         ImageCms.createProfile("sRGB"), outputMode="RGB")
    except (ImageCms.PyCMSError, OSError, ValueError):
        return image


def shrink(upload):
    """A smaller, plain copy of an uploaded photo, or the upload itself if it is already fine."""
    upload.seek(0)
    with _one_at_a_time, Image.open(upload) as photo:
        if photo.width * photo.height > (MOST_HEIC_PIXELS if photo.format == "HEIF" else MOST_PIXELS):
            raise forms.ValidationError("This photo has too many megapixels for the website. "
                                        "Please send it to yourself in a smaller size and upload that copy.")
        if getattr(photo, "n_frames", 1) > 1 and photo.format in ("GIF", "WEBP", "PNG"):
            upload.seek(0)
            return upload  # an animation
        if (photo.format != "HEIF" and max(photo.size) <= LONGEST_SIDE and upload.size <= SMALL_ENOUGH
                and not photo.getexif()):
            upload.seek(0)
            return upload
        profile, clear = photo.info.get("icc_profile"), photo.has_transparency_data
        photo.draft("RGB", (LONGEST_SIDE, LONGEST_SIDE))  # JPEG only: skip detail we are about to drop
        photo.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
        image = ImageOps.exif_transpose(photo)
        if not clear:
            image = (_srgb(image, profile) if profile else image).convert("RGB")
        data = BytesIO()
        if clear:
            image.convert("RGBA").save(data, "PNG", optimize=True)
        else:
            image.save(data, "JPEG", quality=85, optimize=True, progressive=True)
    kind = ("png", "image/png") if clear else ("jpg", "image/jpeg")
    return SimpleUploadedFile(f"{PurePath(upload.name).stem}.{kind[0]}", data.getvalue(), kind[1])


class PhotoForm(BaseImageForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "file" in self.fields:
            # Wagtail's own pixel check opens the whole photo first. shrink() reads the size without doing that.
            self.fields["file"].max_image_pixels = None

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if "file" not in self.changed_data or not upload:
            return upload
        try:
            return shrink(upload)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
            raise forms.ValidationError("This photo could not be read. It may be damaged. "
                                        "Please try another copy.") from error

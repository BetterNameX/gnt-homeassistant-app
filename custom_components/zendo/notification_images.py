"""Notification images: their file names, their age, their URL and their JPEG.

Nothing here imports Home Assistant, so the tests load this module on its own.
``notification_image_store.py`` keeps the files and serves them. See
docs/push-notification-images.md.
"""

from __future__ import annotations

import io
import math
import re
import secrets
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image as PILImage

NOTIFICATION_IMAGE_VIEW_PATH = "/api/zendo/notification_images/{file_name}"

IMAGE_TOKEN_BYTES = 32
IMAGE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60

# A source larger than either is refused before it's decoded, so a wrong path or
# a huge picture can't take the memory of a small Home Assistant host.
MAX_SOURCE_BYTES = 20 * 1024 * 1024
MAX_SOURCE_PIXELS = 50_000_000

# The JPEG sent to phones: no side longer than this, and under 1 MB, which is
# the size the user docs give. A larger image may not show on Android.
MAX_IMAGE_SIDE = 1920
MAX_IMAGE_BYTES = 1_000_000
# Tried in order until the JPEG fits under MAX_IMAGE_BYTES.
JPEG_QUALITIES = (85, 70, 55)

_TOKEN_CHARACTERS = math.ceil(IMAGE_TOKEN_BYTES * 4 / 3)  # unpadded base64url
_IMAGE_FILE_NAME = re.compile(rf"[A-Za-z0-9_-]{{{_TOKEN_CHARACTERS}}}\.jpg")

# Opaque white, behind a transparent image.
_BACKGROUND = (255, 255, 255, 255)


class BNGntNotificationImageError(Exception):
    """The image can't be sent. The message says why, for the log."""


def new_image_file_name() -> str:
    """Return a new image's file name: a random token and ``.jpg``."""
    return f"{secrets.token_urlsafe(IMAGE_TOKEN_BYTES)}.jpg"


def is_image_file_name(name: object) -> bool:
    """Whether ``name`` has the form of a name ``new_image_file_name`` returns."""
    return isinstance(name, str) and _IMAGE_FILE_NAME.fullmatch(name) is not None


def is_image_expired(modified_at: float, now: float) -> bool:
    """Whether an image written at ``modified_at`` is past its age at ``now``."""
    return now - modified_at >= IMAGE_MAX_AGE_SECONDS


def build_image_url(base_url: str, file_name: str) -> str:
    """Return the image's URL under ``base_url``, an origin with no path."""
    return base_url.rstrip("/") + NOTIFICATION_IMAGE_VIEW_PATH.format(
        file_name=file_name
    )


def encode_notification_jpeg(source: bytes) -> bytes:
    """Return ``source``, an image in any format Pillow reads, as the JPEG to send.

    The JPEG is upright, carries none of the source's metadata, has no side
    longer than ``MAX_IMAGE_SIDE`` and is at most ``MAX_IMAGE_BYTES``. Raises
    ``BNGntNotificationImageError`` when that can't be made. Blocking: run it in
    the executor.
    """
    # Home Assistant always has Pillow. Imported here so the tests of the rest of
    # this module run without it.
    from PIL import Image, ImageOps  # noqa: PLC0415

    if len(source) > MAX_SOURCE_BYTES:
        raise BNGntNotificationImageError(
            f"the image is larger than {MAX_SOURCE_BYTES // (1024 * 1024)} MB"
        )

    try:
        with Image.open(io.BytesIO(source)) as opened:
            if opened.width * opened.height > MAX_SOURCE_PIXELS:
                raise BNGntNotificationImageError(
                    f"the image is {opened.width}x{opened.height} pixels, "
                    f"more than {MAX_SOURCE_PIXELS:,}"
                )
            # A JPEG decodes at a fraction of its size when that's enough.
            opened.draft("RGB", (MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            upright = ImageOps.exif_transpose(opened)
            upright.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            picture = _flatten_to_rgb(upright)
    except BNGntNotificationImageError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as err:
        raise BNGntNotificationImageError(
            f"it isn't an image that can be read ({err})"
        ) from err

    for quality in JPEG_QUALITIES:
        output = io.BytesIO()
        picture.save(output, format="JPEG", quality=quality, optimize=True)
        if output.tell() <= MAX_IMAGE_BYTES:
            return output.getvalue()

    raise BNGntNotificationImageError(
        f"the image doesn't fit in {MAX_IMAGE_BYTES:,} bytes as a JPEG"
    )


def _flatten_to_rgb(picture: PILImage) -> PILImage:
    """Return ``picture`` in RGB, with any transparency over white."""
    from PIL import Image  # noqa: PLC0415

    if not picture.has_transparency_data:
        return picture.convert("RGB")

    with_alpha = picture.convert("RGBA")
    background = Image.new("RGBA", with_alpha.size, _BACKGROUND)
    return Image.alpha_composite(background, with_alpha).convert("RGB")

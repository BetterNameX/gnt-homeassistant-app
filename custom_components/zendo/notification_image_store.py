"""Keeps notification images, serves them, and gives their public URLs.

``notification_images.py`` names them, ages them and makes the JPEG. See
docs/push-notification-images.md.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from aiohttp import web

from homeassistant.auth.models import User
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Context, HomeAssistant, callback, split_entity_id
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DOMAIN
from .notification_images import (
    MAX_SOURCE_BYTES,
    NOTIFICATION_IMAGE_VIEW_PATH,
    BNGntNotificationImageError,
    build_image_url,
    encode_notification_jpeg,
    is_image_expired,
    is_image_file_name,
    new_image_file_name,
)

_LOGGER = logging.getLogger(__name__)

# In the configuration folder.
IMAGE_FOLDER = f".{DOMAIN}_notification_images"

PURGE_INTERVAL = timedelta(days=1)

# How long a camera or an image entity has to give its picture.
SNAPSHOT_TIMEOUT_SECONDS = 10

NO_PUBLIC_URL_ISSUE_ID = "no_public_url_for_notification_images"

# Set in hass.data[DOMAIN], which an unload leaves in place, once the view has
# been tried.
_IMAGE_VIEW_TRIED = "notification_image_view_tried"


class BNGntNotificationImageView(HomeAssistantView):
    """Serve a notification image by its file name, until it's past its age.

    It takes no credential. Anything else is a 404: a name of another form, an
    image that's gone, and one past its age that the purge hasn't removed yet.
    """

    url = NOTIFICATION_IMAGE_VIEW_PATH
    name = "api:zendo:notification_image"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def get(self, request: web.Request, file_name: str) -> web.StreamResponse:
        """Answer the image as a JPEG, or a 404."""
        if not is_image_file_name(file_name):
            raise web.HTTPNotFound

        path = _image_folder(self._hass) / file_name
        modified_at = await self._hass.async_add_executor_job(_read_modified_at, path)
        if modified_at is None or is_image_expired(modified_at, time.time()):
            raise web.HTTPNotFound

        return web.FileResponse(
            path,
            headers={
                "Content-Type": "image/jpeg",
                "Cache-Control": "no-store",
            },
        )


@callback
def async_register_notification_image_view(hass: HomeAssistant) -> None:
    """Register the image view, tried once per Home Assistant start.

    Like the time view, it can't be unregistered, so it keeps answering after
    an unload, until Home Assistant restarts. A failure is logged, and setup
    goes on without it.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get(_IMAGE_VIEW_TRIED):
        return
    domain_data[_IMAGE_VIEW_TRIED] = True
    try:
        hass.http.register_view(BNGntNotificationImageView(hass))
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Couldn't register the notification image view", exc_info=True)


@callback
def async_start_notification_image_purge(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Remove the images past their age now, and every ``PURGE_INTERVAL``."""

    async def _async_purge(_now: datetime | None = None) -> None:
        await hass.async_add_executor_job(
            _remove_expired_images, _image_folder(hass), time.time()
        )

    entry.async_create_background_task(
        hass, _async_purge(), "bngnt_purge_notification_images"
    )
    entry.async_on_unload(
        async_track_time_interval(
            hass,
            _async_purge,
            PURGE_INTERVAL,
            name="bngnt_purge_notification_images",
        )
    )


async def async_remove_notification_images(hass: HomeAssistant) -> None:
    """Remove every image, and their folder."""
    await hass.async_add_executor_job(
        partial(shutil.rmtree, _image_folder(hass), ignore_errors=True)
    )


@callback
def raise_if_image_source_refused(
    context: Context,
    user: User | None,
    image_entity: str | None,
    image_file: str | None,
) -> None:
    """Refuse an image that the user who made the call may not send.

    The picture is taken or read with Home Assistant's own access, so the
    caller's is checked here first. A call with no user, such as an
    automation's, may send any image. A user needs to be able to read the
    camera or image entity, and only an administrator may send a file: Home
    Assistant has no permission for files that a user could be checked against.
    """
    if user is None:
        return

    if image_entity is not None and not user.permissions.check_entity(
        image_entity, POLICY_READ
    ):
        raise Unauthorized(
            context=context, entity_id=image_entity, permission=POLICY_READ
        )

    if image_file is not None and not user.is_admin:
        raise Unauthorized(context=context)


async def async_publish_notification_image(
    hass: HomeAssistant,
    image_entity: str | None,
    image_file: str | None,
) -> str | None:
    """Keep the image to send, and return its public URL.

    ``None`` when neither is given, and, with a warning in the log, when the
    image can't be sent: the notification then goes without it. With no public
    ``https`` URL, it also raises a Repairs issue, which is removed the next
    time there is one.
    """
    if image_entity is None and image_file is None:
        return None

    base_url = _async_get_public_base_url(hass)
    if base_url is None:
        _LOGGER.warning(
            "Sending the notification without its image: Home Assistant has no "
            "https URL on the internet. Set its external URL, or turn on remote "
            "access in Home Assistant Cloud"
        )
        _async_create_no_public_url_issue(hass)
        return None
    ir.async_delete_issue(hass, DOMAIN, NO_PUBLIC_URL_ISSUE_ID)

    try:
        source = await _async_read_source(hass, image_entity, image_file)
        jpeg = await hass.async_add_executor_job(encode_notification_jpeg, source)
        file_name = new_image_file_name()
        await hass.async_add_executor_job(
            _write_image, _image_folder(hass), file_name, jpeg
        )
    except BNGntNotificationImageError as err:
        _LOGGER.warning("Sending the notification without its image: %s", err)
        return None
    # A camera or an image entity's integration can raise anything, and the
    # notification goes out whatever went wrong with its image.
    except Exception:  # noqa: BLE001
        _LOGGER.warning(
            "Sending the notification without its image, which couldn't be made",
            exc_info=True,
        )
        return None

    return build_image_url(base_url, file_name)


@callback
def _async_get_public_base_url(hass: HomeAssistant) -> str | None:
    """Return the external URL, or else Home Assistant Cloud's, if ``https``."""
    try:
        return get_url(hass, allow_internal=False, require_ssl=True)
    except NoURLAvailableError:
        return None


@callback
def _async_create_no_public_url_issue(hass: HomeAssistant) -> None:
    # Not persistent: a restart clears it, and the next image asked for without
    # a URL raises it again.
    ir.async_create_issue(
        hass,
        DOMAIN,
        NO_PUBLIC_URL_ISSUE_ID,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=NO_PUBLIC_URL_ISSUE_ID,
    )


async def _async_read_source(
    hass: HomeAssistant, image_entity: str | None, image_file: str | None
) -> bytes:
    if image_entity is not None:
        return await _async_take_snapshot(hass, image_entity)
    if image_file is not None:
        return await hass.async_add_executor_job(_read_allowed_file, hass, image_file)
    raise BNGntNotificationImageError("no image was given")


async def _async_take_snapshot(hass: HomeAssistant, entity_id: str) -> bytes:
    """Return the picture a camera or an image entity has now."""
    domain = split_entity_id(entity_id)[0]

    if domain == "camera":
        # Imported here: the integration works without any camera set up.
        from homeassistant.components.camera import (  # noqa: PLC0415
            async_get_image as async_get_camera_image,
        )

        try:
            image = await async_get_camera_image(
                hass, entity_id, timeout=SNAPSHOT_TIMEOUT_SECONDS
            )
        except HomeAssistantError as err:
            raise BNGntNotificationImageError(
                f"{entity_id} gave no image ({err})"
            ) from err
        return image.content

    if domain == "image":
        from homeassistant.components.image.const import (  # noqa: PLC0415
            DATA_COMPONENT as IMAGE_DATA_COMPONENT,
        )

        component = hass.data.get(IMAGE_DATA_COMPONENT)
        entity = component.get_entity(entity_id) if component is not None else None
        if entity is None:
            raise BNGntNotificationImageError(f"{entity_id} wasn't found")

        try:
            async with asyncio.timeout(SNAPSHOT_TIMEOUT_SECONDS):
                content = await entity.async_image()
        except TimeoutError as err:
            raise BNGntNotificationImageError(
                f"{entity_id} gave no image in {SNAPSHOT_TIMEOUT_SECONDS} seconds"
            ) from err
        if not content:
            raise BNGntNotificationImageError(f"{entity_id} has no image")
        return content

    raise BNGntNotificationImageError(f"{entity_id} isn't a camera or an image")


def _read_allowed_file(hass: HomeAssistant, path: str) -> bytes:
    """Return the file at ``path``, if Home Assistant allows it to be read.

    Blocking: run it in the executor.
    """
    if not os.path.isabs(path):
        raise BNGntNotificationImageError(
            f"{path} isn't a full path, such as /config/www/snapshot.jpg"
        )
    if not hass.config.is_allowed_path(path):
        raise BNGntNotificationImageError(
            f"{path} isn't in a folder Home Assistant allows to be read. "
            "Use the www or media folder, or add its folder to "
            "allowlist_external_dirs"
        )

    file = Path(path)
    if not file.is_file():
        raise BNGntNotificationImageError(f"{path} isn't a file")
    if file.stat().st_size > MAX_SOURCE_BYTES:
        raise BNGntNotificationImageError(
            f"{path} is larger than {MAX_SOURCE_BYTES // (1024 * 1024)} MB"
        )
    return file.read_bytes()


def _image_folder(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(IMAGE_FOLDER))


def _write_image(folder: Path, file_name: str, jpeg: bytes) -> None:
    folder.mkdir(mode=0o700, exist_ok=True)
    (folder / file_name).write_bytes(jpeg)


def _read_modified_at(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _remove_expired_images(folder: Path, now: float) -> None:
    """Remove the images in ``folder`` past their age. Other files stay."""
    try:
        paths = list(folder.iterdir())
    except FileNotFoundError:
        return

    for path in paths:
        if not is_image_file_name(path.name):
            continue
        try:
            if is_image_expired(path.stat().st_mtime, now):
                path.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            _LOGGER.warning("Couldn't remove %s", path, exc_info=True)

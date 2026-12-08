# Push Notification Images - Home Assistant Guide

> **Note:** This document is intended as context for AI-assisted development. For user-facing documentation, see https://docs.myzendo.com

From UNRELEASED, `zendo.send_notification` takes `image_entity` or `image_file` and shows the image in the notification. The code is in `custom_components/zendo/notification_image_store.py` and `notification_images.py`.

---

## How the Image Reaches a Phone

A push carries the image's URL, never the image. The integration sends it as an `IMAGE` attachment, the notifications worker passes it on to the push as `richContent.image`, and each phone or tablet downloads the image from Home Assistant when the push arrives. So:

- **The URL must be reachable from the internet, and `https`.** The iOS notification extension can't download over plain `http`.
- **7 days only has to cover a device that was off for a while.** Nothing in the app reads the URL once the notification is shown.

---

## What Comes from Home Assistant

- `notify.send_message` can't carry an image: Home Assistant's notify entities take a message and a title only.
- Under Home Assistant's built-in groups, a user can read and control every entity and a read-only user can only read. So a read-only user can't send at all, and the entity checks matter only under a narrower policy.
- A script a user runs carries that user, so a script that sends a file works only for an administrator, or when an automation runs it.
- Home Assistant's backups include the image folder, as they include the rest of the config folder.

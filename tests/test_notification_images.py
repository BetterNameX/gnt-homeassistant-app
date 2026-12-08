"""Tests for custom_components/zendo/notification_images.py.

Run from the repository root:

    python3 -m unittest discover -s tests -v

Needs nothing from Home Assistant: the module is loaded from its file, not as
part of the integration's package. The JPEG tests need Pillow, which Home
Assistant always has, and are skipped without it.
"""

from __future__ import annotations

import importlib.util
import io
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
MODULE_PATH = ROOT / "custom_components" / "zendo" / "notification_images.py"

_spec = importlib.util.spec_from_file_location("bngnt_notification_images", MODULE_PATH)
images = importlib.util.module_from_spec(_spec)
sys.modules["bngnt_notification_images"] = images
_spec.loader.exec_module(images)

try:
    from PIL import Image
except ImportError:
    Image = None

needs_pillow = unittest.skipIf(Image is None, "Pillow isn't installed")

EXIF_ORIENTATION = 0x0112
# The Orientation value for a picture taken with the camera turned a quarter
# clockwise: shown upright, it's taller than it's stored.
ROTATED_A_QUARTER = 6


class FileNameTest(unittest.TestCase):
    def test_a_new_name_has_the_form_the_view_takes(self):
        for _ in range(1000):
            self.assertTrue(images.is_image_file_name(images.new_image_file_name()))

    def test_a_new_name_carries_the_whole_token(self):
        name = images.new_image_file_name()
        token = name.removesuffix(".jpg")

        self.assertEqual(len(token), 43)
        self.assertGreaterEqual(images.IMAGE_TOKEN_BYTES, 32)

    def test_no_two_names_are_the_same(self):
        names = {images.new_image_file_name() for _ in range(10_000)}

        self.assertEqual(len(names), 10_000)

    def test_any_other_name_is_refused(self):
        name = images.new_image_file_name()
        token = name.removesuffix(".jpg")
        for other in [
            None,
            "",
            42,
            b"x" * 43 + b".jpg",
            token,
            token + ".png",
            token + ".jpg.jpg",
            token + ".JPG",
            token[:-1] + ".jpg",
            token + "a.jpg",
            "../" + name,
            "a/" + token[2:] + ".jpg",
            "." + token[1:] + ".jpg",
            token[:-1] + "=.jpg",
            token[:-1] + "%.jpg",
            token[:-1] + "é.jpg",
            token[:-1] + "\x00.jpg",
            name + "\n",
            " " + name,
        ]:
            with self.subTest(other=other):
                self.assertFalse(images.is_image_file_name(other))


class AgeTest(unittest.TestCase):
    def test_an_image_lasts_seven_days(self):
        written = 1_000_000.0
        max_age = 7 * 24 * 60 * 60

        self.assertFalse(images.is_image_expired(written, written))
        self.assertFalse(images.is_image_expired(written, written + max_age - 1))
        self.assertTrue(images.is_image_expired(written, written + max_age))

    def test_an_image_written_after_now_isnt_expired(self):
        self.assertFalse(images.is_image_expired(2_000.0, 1_000.0))


class UrlTest(unittest.TestCase):
    def test_the_url_is_the_view_under_the_base_url(self):
        name = images.new_image_file_name()

        for base in ["https://example.duckdns.org", "https://example.duckdns.org/"]:
            with self.subTest(base=base):
                self.assertEqual(
                    images.build_image_url(base, name),
                    f"https://example.duckdns.org/api/zendo/notification_images/{name}",
                )


def encode(picture, file_format="PNG", **save_options):
    source = io.BytesIO()
    picture.save(source, format=file_format, **save_options)
    return images.encode_notification_jpeg(source.getvalue())


def decode(jpeg):
    picture = Image.open(io.BytesIO(jpeg))
    picture.load()
    return picture


def noise(size):
    generator = random.Random(1)
    return Image.frombytes(
        "RGB", size, bytes(generator.getrandbits(8) for _ in range(size[0] * size[1] * 3))
    )


@needs_pillow
class EncodeTest(unittest.TestCase):
    def test_a_png_becomes_a_jpeg_of_the_same_size(self):
        picture = decode(encode(Image.new("RGB", (640, 480), (10, 120, 200))))

        self.assertEqual(picture.format, "JPEG")
        self.assertEqual(picture.mode, "RGB")
        self.assertEqual(picture.size, (640, 480))

    def test_a_jpeg_is_encoded_again(self):
        picture = decode(
            encode(Image.new("RGB", (320, 240), (200, 30, 30)), "JPEG", quality=100)
        )

        self.assertEqual(picture.format, "JPEG")
        self.assertEqual(picture.size, (320, 240))

    def test_a_large_picture_is_scaled_down_to_its_longest_side(self):
        picture = decode(encode(Image.new("RGB", (4000, 3000), (0, 0, 0)), "JPEG"))

        self.assertEqual(picture.size, (1920, 1440))

    def test_a_tall_picture_is_scaled_down_too(self):
        picture = decode(encode(Image.new("RGB", (1000, 4000), (0, 0, 0))))

        self.assertEqual(picture.size, (480, 1920))

    def test_a_small_picture_isnt_scaled_up(self):
        picture = decode(encode(Image.new("RGB", (16, 9), (0, 0, 0))))

        self.assertEqual(picture.size, (16, 9))

    def test_a_turned_picture_comes_out_upright(self):
        stored = Image.new("RGB", (400, 300), (0, 0, 0))
        exif = Image.Exif()
        exif[EXIF_ORIENTATION] = ROTATED_A_QUARTER

        picture = decode(encode(stored, "JPEG", exif=exif.tobytes()))

        self.assertEqual(picture.size, (300, 400))

    def test_the_metadata_is_left_out(self):
        exif = Image.Exif()
        exif[0x010F] = "A camera maker"
        exif[0x9003] = "2026:12:07 08:00:00"

        picture = decode(
            encode(Image.new("RGB", (64, 64), (0, 0, 0)), "JPEG", exif=exif.tobytes())
        )

        self.assertEqual(dict(picture.getexif()), {})
        self.assertNotIn("exif", picture.info)

    def test_transparency_is_shown_over_white(self):
        transparent = Image.new("RGBA", (32, 32), (0, 0, 0, 0))

        picture = decode(encode(transparent))

        red, green, blue = picture.getpixel((16, 16))
        self.assertGreater(min(red, green, blue), 245)

    def test_a_palette_picture_with_transparency_is_shown_over_white(self):
        transparent = Image.new("RGBA", (32, 32), (0, 0, 0, 0)).convert("P")
        transparent.info["transparency"] = 0

        picture = decode(encode(transparent))

        self.assertGreater(min(picture.getpixel((16, 16))), 245)

    def test_the_first_frame_of_an_animation_is_sent(self):
        frames = [Image.new("RGB", (50, 40), colour) for colour in ("red", "blue")]
        source = io.BytesIO()
        frames[0].save(source, format="GIF", save_all=True, append_images=frames[1:])

        picture = decode(images.encode_notification_jpeg(source.getvalue()))

        self.assertEqual(picture.size, (50, 40))
        red, _, blue = picture.getpixel((25, 20))
        self.assertGreater(red, 200)
        self.assertLess(blue, 60)

    def test_a_detailed_picture_still_fits(self):
        jpeg = encode(noise((1920, 1080)))

        self.assertLessEqual(len(jpeg), images.MAX_IMAGE_BYTES)

    def test_a_lower_quality_is_tried_when_the_first_is_too_large(self):
        source = io.BytesIO()
        noise((400, 300)).save(source, format="PNG")
        at_best = io.BytesIO()
        noise((400, 300)).save(at_best, format="JPEG", quality=85, optimize=True)

        with mock.patch.object(images, "MAX_IMAGE_BYTES", at_best.tell() - 1):
            jpeg = images.encode_notification_jpeg(source.getvalue())

        self.assertLess(len(jpeg), at_best.tell())

    def test_a_picture_that_never_fits_is_refused(self):
        with (
            mock.patch.object(images, "MAX_IMAGE_BYTES", 100),
            self.assertRaises(images.BNGntNotificationImageError),
        ):
            encode(noise((200, 200)))

    def test_too_many_pixels_are_refused_before_decoding(self):
        with (
            mock.patch.object(images, "MAX_SOURCE_PIXELS", 99),
            self.assertRaises(images.BNGntNotificationImageError) as caught,
        ):
            encode(Image.new("RGB", (10, 10), (0, 0, 0)))

        self.assertIn("10x10", str(caught.exception))

    def test_too_many_bytes_are_refused(self):
        with (
            mock.patch.object(images, "MAX_SOURCE_BYTES", 10),
            self.assertRaises(images.BNGntNotificationImageError),
        ):
            encode(Image.new("RGB", (10, 10), (0, 0, 0)))

    def test_what_isnt_an_image_is_refused(self):
        for source in [
            b"",
            b"not an image",
            b"\xff\xd8\xff" + b"\x00" * 100,
            b"\x89PNG\r\n\x1a\n" + b"\x00" * 100,
            b"-----BEGIN PRIVATE KEY-----\nMIIE\n-----END PRIVATE KEY-----\n",
        ]:
            with (
                self.subTest(source=source[:16]),
                self.assertRaises(images.BNGntNotificationImageError),
            ):
                images.encode_notification_jpeg(source)

    def test_a_cut_off_image_is_refused(self):
        source = io.BytesIO()
        noise((300, 300)).save(source, format="PNG")

        with self.assertRaises(images.BNGntNotificationImageError):
            images.encode_notification_jpeg(source.getvalue()[: source.tell() // 2])


if __name__ == "__main__":
    unittest.main()

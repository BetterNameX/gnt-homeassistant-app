"""Tests for ``zendo/v2/info`` in custom_components/zendo/device_api.py: its
fields, Home Assistant's instance ID in its answer, and that the answer never
fails for it.

Run from the repository root:

    python3 -m unittest discover -s tests -v

Needs PyJWT and cryptography, as test_device_auth.py does, and nothing from Home
Assistant: the package's modules are loaded from their files, without its
``__init__.py``, and every Home Assistant, voluptuous and aiohttp name they
import is a stand-in. The few that the command uses when it runs are given the
behaviour Home Assistant's have, in ``_OVERRIDES``. The instance ID and the time
view's URLs, which come from Home Assistant, are patched in each test.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = ROOT / "custom_components" / "zendo"
PACKAGE = "bngnt_info_package"

# Every module under these names is a stand-in.
_STAND_IN_ROOTS = frozenset({"homeassistant", "voluptuous", "aiohttp"})


class _StandInType(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _stand_in(name)


class _StandIn(metaclass=_StandInType):
    """Anything a module does with an imported name as it loads: subclass it,
    call it, read from it or subscript it."""

    def __init__(self, *args, **kwargs):
        pass

    def __class_getitem__(cls, item):
        return cls

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _stand_in(name)

    def __call__(self, *args, **kwargs):
        return _StandIn()


def _stand_in(name):
    return _StandInType(name, (_StandIn,), {})


class _Marker(str):
    """``vol.Required`` and ``vol.Optional``: equal to the key they mark, as
    voluptuous's are."""

    def __new__(cls, schema, *args, **kwargs):
        return super().__new__(cls, schema)


class _Schema(_StandIn):
    def __init__(self, schema=None, *args, **kwargs):
        self.schema = schema


class _All(_StandIn):
    def __init__(self, *validators, **kwargs):
        self.validators = validators


def _websocket_command(schema):
    """Read the command's type from its schema, as Home Assistant's does."""
    if isinstance(schema, dict):
        command = schema["type"]
    else:
        command = schema.validators[0].schema["type"]

    def decorate(func):
        func._ws_command = command
        func._ws_schema = schema
        return func

    return decorate


def _unchanged(func):
    return func


class _HomeAssistantError(Exception):
    pass


class _ServiceValidationError(_HomeAssistantError):
    pass


# ``async_response`` leaves the handler a coroutine function, for the tests to await.
_OVERRIDES = {
    "homeassistant.core": {"callback": _unchanged},
    "homeassistant.components.websocket_api": {
        "websocket_command": _websocket_command,
        "async_response": _unchanged,
        "ERR_INVALID_FORMAT": "invalid_format",
    },
    "homeassistant.exceptions": {
        "HomeAssistantError": _HomeAssistantError,
        "ServiceValidationError": _ServiceValidationError,
    },
    "voluptuous": {"Schema": _Schema, "All": _All, "Required": _Marker, "Optional": _Marker},
}


class _StandInModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        fullname = f"{self.__name__}.{name}"
        if fullname in _OVERRIDES:
            return importlib.import_module(fullname)
        return _stand_in(name)


class _StandInFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition(".")[0] not in _STAND_IN_ROOTS:
            return None
        return importlib.util.spec_from_loader(fullname, self, is_package=True)

    def create_module(self, spec):
        return _StandInModule(spec.name)

    def exec_module(self, module):
        module.__dict__.update(_OVERRIDES.get(module.__name__, {}))


def _load_package():
    """Load device_api.py and what it imports, and leave ``sys.modules`` as it was."""
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(PACKAGE_DIR)]
    finder = _StandInFinder()
    with patch.dict(sys.modules):
        for name in list(sys.modules):
            if name.partition(".")[0] in _STAND_IN_ROOTS:
                del sys.modules[name]
        sys.modules[PACKAGE] = package
        sys.meta_path.insert(0, finder)
        try:
            importlib.import_module(f"{PACKAGE}.device_api")
        finally:
            sys.meta_path.remove(finder)
    return package


device_api = _load_package().device_api

COMMAND = "zendo/v2/info"
INSTANCE_ID = "5e7f2b1c9a4d4e0f8b3a6c2d1e0f9a8b"
TIME_URLS = ["http://192.168.1.20:8123/api/zendo/time"]


def _handler():
    return next(h for h in device_api._COMMANDS if h._ws_command == COMMAND)


class _Connection:
    def __init__(self):
        self.results = []
        self.errors = []

    def send_result(self, msg_id, result=None):
        self.results.append((msg_id, result))

    def send_error(self, msg_id, code, message):
        self.errors.append((msg_id, code, message))


class InfoTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.hass = SimpleNamespace(data={})
        self.entry = SimpleNamespace(data={device_api.CONF_LINKED_SITE_ID: "site_1"})
        auth = device_api.BNGntDeviceAuth(self.hass, self.entry, None, None, None)
        self.hass.data[device_api.DOMAIN] = {"device_auth": auth}
        self.instance_id = self._patch(
            "async_get_instance_id", AsyncMock(return_value=INSTANCE_ID)
        )
        self._patch("async_time_urls", lambda hass: list(TIME_URLS))

    def _patch(self, name, value):
        patcher = patch.object(device_api, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    async def _info(self):
        connection = _Connection()
        await _handler()(self.hass, connection, {"id": 1, "type": COMMAND})
        return connection

    def test_registered_with_no_fields(self):
        schema = _handler()._ws_schema.validators[0].schema
        self.assertEqual(schema, {"type": COMMAND})

    async def test_the_answer_has_the_instance_id(self):
        connection = await self._info()
        self.assertEqual(
            connection.results,
            [
                (
                    1,
                    {
                        "version": device_api.INTEGRATION_VERSION,
                        "linked": True,
                        "instance_id": INSTANCE_ID,
                        "time_urls": TIME_URLS,
                    },
                )
            ],
        )
        self.assertEqual(connection.errors, [])
        self.instance_id.assert_awaited_once_with(self.hass)

    async def test_an_unlinked_home_assistant_has_it_too(self):
        self.entry.data = {}
        connection = await self._info()
        [(_, result)] = connection.results
        self.assertIs(result["linked"], False)
        self.assertEqual(result["instance_id"], INSTANCE_ID)

    async def test_an_instance_id_that_cant_be_read_is_null(self):
        for error in (OSError("unreadable"), _HomeAssistantError("storage"), ValueError()):
            with self.subTest(error=type(error).__name__):
                self.instance_id.side_effect = error
                with self.assertLogs(device_api._LOGGER, "DEBUG"):
                    connection = await self._info()
                self.assertEqual(connection.errors, [])
                [(_, result)] = connection.results
                self.assertEqual(
                    result,
                    {
                        "version": device_api.INTEGRATION_VERSION,
                        "linked": True,
                        "instance_id": None,
                        "time_urls": TIME_URLS,
                    },
                )

    async def test_an_instance_id_that_isnt_a_string_is_null(self):
        for value in (None, "", 1234, b"5e7f2b1c", ["5e7f2b1c"], {"uuid": INSTANCE_ID}):
            with self.subTest(value=value):
                self.instance_id.return_value = value
                connection = await self._info()
                self.assertEqual(connection.errors, [])
                [(_, result)] = connection.results
                self.assertIsNone(result["instance_id"])

    async def test_after_an_unload_it_answers_not_set_up(self):
        self.hass.data[device_api.DOMAIN] = {}
        connection = await self._info()
        self.assertEqual(connection.errors, [(1, "not_set_up", "Zendo isn't set up")])
        self.assertEqual(connection.results, [])
        self.instance_id.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

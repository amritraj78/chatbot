import importlib.util
import os
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import atexit

# Synthetic test-only defaults (real credentials/IDs are never hardcoded in config.py — A5/A43)
_TEST_ENV_DEFAULTS = {
    "TESTING": "1",
    "OWNER_ID": "100000001",
    "DATABASE_CHANNEL": "test_db_channel",
    "DATABASE_GROUP": "-1001234567890",
    "DATABASE_CHAT": "test_db_chat",
}
_SAVED_PARENT_ENV: dict = {}


def _apply_test_env() -> None:
    for k, v in _TEST_ENV_DEFAULTS.items():
        if k not in _SAVED_PARENT_ENV:
            _SAVED_PARENT_ENV[k] = os.environ.get(k)
        os.environ[k] = v


def restore_test_env() -> None:
    """Restore parent environment variables saved prior to test bootstrap."""
    for k, prev in list(_SAVED_PARENT_ENV.items()):
        if prev is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = prev
    _SAVED_PARENT_ENV.clear()


_apply_test_env()
atexit.register(restore_test_env)


def _package_installed(mod_name: str) -> bool:
    """Return True if the top-level package exists in the Python environment."""
    root = mod_name.split(".", 1)[0]
    try:
        return importlib.util.find_spec(root) is not None
    except (ValueError, ModuleNotFoundError):
        return False


def _make_fake_psutil() -> types.ModuleType:
    """Lightweight numeric psutil stub used ONLY when real psutil is not installed."""
    mod = types.ModuleType("psutil")

    class _FakePsutilProcess:
        def memory_info(self):
            return SimpleNamespace(rss=64 * 1024 * 1024, vms=128 * 1024 * 1024)

        def cpu_percent(self, interval=None):
            return 12.5

    mod.Process = lambda *a, **k: _FakePsutilProcess()
    mod.cpu_percent = lambda *a, **k: 12.5
    mod.virtual_memory = lambda *a, **k: SimpleNamespace(
        percent=42.0, total=2 * 1024**3, available=1024**3, used=1024**3
    )
    mod.disk_usage = lambda *a, **k: SimpleNamespace(
        percent=35.0, total=20 * 1024**3, free=13 * 1024**3
    )
    return mod


def setup_mocks():
    # Only stub optional third-party libraries that are genuinely missing in the test environment.
    # Never replace real installed packages (e.g. requests, urllib3, psutil) with MagicMocks (N5-1).
    OPTIONAL_MOCK_MODULES = [
        "dotenv", "pymongo", "motor", "motor.motor_asyncio",
        "pyrogram", "pyrogram.enums", "pyrogram.types",
        "pyrogram.errors", "pyrogram.errors.exceptions",
        "pyrogram.errors.exceptions.bad_request_400",
        "uvloop", "Abg", "flask", "speedtest",
    ]

    for mod_name in OPTIONAL_MOCK_MODULES:
        if mod_name not in sys.modules and not _package_installed(mod_name):
            m = MagicMock()
            m.on_message = MagicMock(return_value=lambda f: f)
            m.on_callback_query = MagicMock(return_value=lambda f: f)
            m.on_edited_message = MagicMock(return_value=lambda f: f)
            sys.modules[mod_name] = m

    if "psutil" not in sys.modules and not _package_installed("psutil"):
        sys.modules["psutil"] = _make_fake_psutil()

    if "instagram_private_api" not in sys.modules and not _package_installed("instagram_private_api"):
        ig_mod = MagicMock()

        class _IgBaseClient:
            def __init__(self, *args, **kwargs):
                pass

        class _IgClientError(Exception):
            pass

        class _IgClientLoginRequiredError(_IgClientError):
            pass

        class _IgClientCookieExpiredError(_IgClientError):
            pass

        class _IgClientCheckpointRequiredError(_IgClientError):
            pass

        class _IgClientChallengeRequiredError(_IgClientError):
            pass

        class _IgClientLoginError(_IgClientError):
            pass

        class _IgClientThrottledError(_IgClientError):
            pass

        class _IgClientSentryBlockError(_IgClientError):
            pass

        class _IgClientCompatPatch:
            @staticmethod
            def user(data):
                return data

        ig_mod.Client = _IgBaseClient
        ig_mod.ClientError = _IgClientError
        ig_mod.ClientLoginRequiredError = _IgClientLoginRequiredError
        ig_mod.ClientCookieExpiredError = _IgClientCookieExpiredError
        ig_mod.ClientCheckpointRequiredError = _IgClientCheckpointRequiredError
        ig_mod.ClientChallengeRequiredError = _IgClientChallengeRequiredError
        ig_mod.ClientLoginError = _IgClientLoginError
        ig_mod.ClientThrottledError = _IgClientThrottledError
        ig_mod.ClientSentryBlockError = _IgClientSentryBlockError
        ig_mod.ClientCompatPatch = _IgClientCompatPatch
        sys.modules["instagram_private_api"] = ig_mod

    pyro_enums = sys.modules.get("pyrogram.enums")
    if isinstance(pyro_enums, MagicMock):
        if not hasattr(pyro_enums, "ChatType") or isinstance(pyro_enums.ChatType, MagicMock):
            class MockChatType:
                SUPERGROUP = "supergroup"
                GROUP = "group"
                FORUM = "forum"
                PRIVATE = "private"
                CHANNEL = "channel"
            pyro_enums.ChatType = MockChatType

        if not hasattr(pyro_enums, "ParseMode") or isinstance(pyro_enums.ParseMode, MagicMock):
            class MockParseMode:
                DEFAULT = "default"
                MARKDOWN = "markdown"
                HTML = "html"
                DISABLED = "disabled"
            pyro_enums.ParseMode = MockParseMode

        if not hasattr(pyro_enums, "ChatMemberStatus") or isinstance(pyro_enums.ChatMemberStatus, MagicMock):
            class MockChatMemberStatus:
                OWNER = "owner"
                ADMINISTRATOR = "administrator"
                MEMBER = "member"
            pyro_enums.ChatMemberStatus = MockChatMemberStatus

        if not hasattr(pyro_enums, "ChatAction") or isinstance(pyro_enums.ChatAction, MagicMock):
            class MockChatAction:
                TYPING = "typing"
                RECORD_AUDIO = "record_audio"
                UPLOAD_PHOTO = "upload_photo"
                CHOOSE_STICKER = "choose_sticker"
            pyro_enums.ChatAction = MockChatAction

        if not hasattr(pyro_enums, "MessageEntityType") or isinstance(pyro_enums.MessageEntityType, MagicMock):
            class MockMessageEntityType:
                MENTION = "mention"
                TEXT_MENTION = "text_mention"
                URL = "url"
                TEXT_LINK = "text_link"
            pyro_enums.MessageEntityType = MockMessageEntityType

    pyro_mod = sys.modules.get("pyrogram")
    if isinstance(pyro_mod, MagicMock):
        if isinstance(getattr(pyro_mod, "Client", None), MagicMock):
            class _MockPyroClient:
                def __init__(self, *args, **kwargs):
                    self.me = None
                    self.username = kwargs.get("name", "mock_bot")
                    self.is_connected = False

                @staticmethod
                def on_message(*args, **kwargs):
                    return lambda f: f

                @staticmethod
                def on_callback_query(*args, **kwargs):
                    return lambda f: f

                @staticmethod
                def on_edited_message(*args, **kwargs):
                    return lambda f: f

            pyro_mod.Client = _MockPyroClient
        if isinstance(getattr(pyro_mod, "StopPropagation", None), MagicMock):
            class _StopPropagation(Exception):
                pass
            pyro_mod.StopPropagation = _StopPropagation
        if isinstance(getattr(pyro_mod, "ContinuePropagation", None), MagicMock):
            class _ContinuePropagation(Exception):
                pass
            pyro_mod.ContinuePropagation = _ContinuePropagation

    pyro_errors = sys.modules.get("pyrogram.errors")
    if isinstance(pyro_errors, MagicMock):
        class _PyroRPCError(Exception):
            pass

        class _PyroFloodWait(_PyroRPCError):
            def __init__(self, value=1):
                self.value = value
                super().__init__(f"FloodWait {value}")

        for _err_name in (
            "ChatAdminRequired", "UserNotParticipant", "ChatWriteForbidden",
            "PeerIdInvalid", "UserIsBlocked", "InputUserDeactivated",
            "MessageNotModified", "ChatForwardsRestricted", "Forbidden", "BadRequest",
        ):
            if isinstance(getattr(pyro_errors, _err_name, None), MagicMock):
                setattr(pyro_errors, _err_name, type(_err_name, (_PyroRPCError,), {}))
        if isinstance(getattr(pyro_errors, "RPCError", None), MagicMock):
            pyro_errors.RPCError = _PyroRPCError
        if isinstance(getattr(pyro_errors, "FloodWait", None), MagicMock):
            pyro_errors.FloodWait = _PyroFloodWait
        bad_req = sys.modules.get("pyrogram.errors.exceptions.bad_request_400")
        if bad_req is not None:
            for _ename in ("AccessTokenExpired", "AccessTokenInvalid"):
                if isinstance(getattr(bad_req, _ename, None), MagicMock):
                    setattr(bad_req, _ename, type(_ename, (_PyroRPCError,), {}))

    pyro_types = sys.modules.get("pyrogram.types")
    if isinstance(pyro_types, MagicMock):
        def make_dummy_type(name):
            class Dummy:
                text = ""
                callback_data = None
                url = None
                inline_keyboard = ()

                def __init__(self, *args, **kwargs):
                    self.text = ""
                    self.callback_data = None
                    self.url = None
                    self.inline_keyboard = []
                    for k, v in kwargs.items():
                        setattr(self, k, v)
                    if args:
                        self._args = args
                        if not self.text and isinstance(args[0], str):
                            self.text = args[0]
                        if not self.inline_keyboard and isinstance(args[0], list):
                            self.inline_keyboard = args[0]

                def continue_propagation(self):
                    pass

                def stop_propagation(self):
                    pass
            Dummy.__name__ = name
            return Dummy

        for t_name in ("User", "Chat", "Message", "CallbackQuery", "InlineKeyboardButton", "InlineKeyboardMarkup"):
            if not hasattr(pyro_types, t_name) or isinstance(getattr(pyro_types, t_name), MagicMock):
                setattr(pyro_types, t_name, make_dummy_type(t_name))


setup_mocks()


_ORIG_SOCKET_CONNECT = None
_ORIG_SOCKET_CONNECT_EX = None
_ORIG_SOCKET_SENDTO = None
_ORIG_CREATE_CONNECTION = None
_ORIG_GETADDRINFO = None
_HERMETIC_SOCKET_GUARD_INSTALLED = False
_SOCKET_GUARD_BLOCKED_HITS = 0


def get_socket_guard_blocked_hits() -> int:
    return int(_SOCKET_GUARD_BLOCKED_HITS)


def reset_socket_guard_blocked_hits() -> None:
    global _SOCKET_GUARD_BLOCKED_HITS
    _SOCKET_GUARD_BLOCKED_HITS = 0


def _is_loopback_host(host: str) -> bool:
    h = str(host or "").strip().lower().strip("[]")
    return h in ("", "localhost", "127.0.0.1", "::1", "0.0.0.0") or h.startswith("127.")


def install_hermetic_socket_guard() -> None:
    """Block non-loopback outbound TCP/UDP/DNS during tests so unmocked network calls fail fast (T5-6)."""
    global _ORIG_SOCKET_CONNECT, _ORIG_SOCKET_CONNECT_EX, _ORIG_SOCKET_SENDTO
    global _ORIG_CREATE_CONNECTION, _ORIG_GETADDRINFO, _HERMETIC_SOCKET_GUARD_INSTALLED
    if _HERMETIC_SOCKET_GUARD_INSTALLED:
        return
    import socket as _sock

    _ORIG_SOCKET_CONNECT = _sock.socket.connect
    _ORIG_SOCKET_CONNECT_EX = _sock.socket.connect_ex
    _ORIG_SOCKET_SENDTO = _sock.socket.sendto
    _ORIG_CREATE_CONNECTION = _sock.create_connection
    _ORIG_GETADDRINFO = _sock.getaddrinfo

    def _record_and_block(msg: str) -> None:
        global _SOCKET_GUARD_BLOCKED_HITS
        _SOCKET_GUARD_BLOCKED_HITS += 1
        raise RuntimeError(msg)

    def _guarded_connect(self, address):
        if self.family in (_sock.AF_INET, _sock.AF_INET6) and isinstance(address, tuple) and address:
            if not _is_loopback_host(address[0]):
                _record_and_block(f"External network blocked in hermetic test mode (T5-6): {address[0]}")
        return _ORIG_SOCKET_CONNECT(self, address)

    def _guarded_connect_ex(self, address):
        if self.family in (_sock.AF_INET, _sock.AF_INET6) and isinstance(address, tuple) and address:
            if not _is_loopback_host(address[0]):
                _record_and_block(f"External network blocked in hermetic test mode (T5-6): {address[0]}")
        return _ORIG_SOCKET_CONNECT_EX(self, address)

    def _guarded_sendto(self, data, *args):
        address = args[-1] if args else None
        if self.family in (_sock.AF_INET, _sock.AF_INET6) and isinstance(address, tuple) and address:
            if not _is_loopback_host(address[0]):
                _record_and_block(f"External UDP network blocked in hermetic test mode (T5-6): {address[0]}")
        return _ORIG_SOCKET_SENDTO(self, data, *args)

    def _guarded_create_connection(address, *args, **kwargs):
        if isinstance(address, tuple) and address and not _is_loopback_host(address[0]):
            _record_and_block(f"External network blocked in hermetic test mode (T5-6): {address[0]}")
        return _ORIG_CREATE_CONNECTION(address, *args, **kwargs)

    def _guarded_getaddrinfo(host, port, *args, **kwargs):
        if host is not None and not _is_loopback_host(str(host)):
            _record_and_block(f"External DNS lookup blocked in hermetic test mode (T5-6): {host}")
        return _ORIG_GETADDRINFO(host, port, *args, **kwargs)

    _sock.socket.connect = _guarded_connect
    _sock.socket.connect_ex = _guarded_connect_ex
    _sock.socket.sendto = _guarded_sendto
    _sock.create_connection = _guarded_create_connection
    _sock.getaddrinfo = _guarded_getaddrinfo
    _HERMETIC_SOCKET_GUARD_INSTALLED = True


install_hermetic_socket_guard()

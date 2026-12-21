import os
import sys
from unittest.mock import MagicMock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

def setup_mocks():
    MOCK_MODULES = [
        "dotenv", "pymongo", "motor", "motor.motor_asyncio",
        "pyrogram", "pyrogram.enums", "pyrogram.types",
        "pyrogram.errors", "pyrogram.errors.exceptions",
        "pyrogram.errors.exceptions.bad_request_400",
        "uvloop", "Abg", "flask", "speedtest", "psutil",
        "requests", "requests.adapters",
        "urllib3", "urllib3.util", "urllib3.util.retry",
    ]

    for mod_name in MOCK_MODULES:
        if mod_name not in sys.modules:
            m = MagicMock()
            m.on_message = MagicMock(return_value=lambda f: f)
            m.on_callback_query = MagicMock(return_value=lambda f: f)
            sys.modules[mod_name] = m

    if "instagram_private_api" not in sys.modules:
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

    pyro_enums = sys.modules["pyrogram.enums"]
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

    pyro_mod = sys.modules["pyrogram"]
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
            pyro_mod.Client = _MockPyroClient
    if isinstance(getattr(pyro_mod, "StopPropagation", None), MagicMock):
        class _StopPropagation(Exception):
            pass
        pyro_mod.StopPropagation = _StopPropagation
    if isinstance(getattr(pyro_mod, "ContinuePropagation", None), MagicMock):
        class _ContinuePropagation(Exception):
            pass
        pyro_mod.ContinuePropagation = _ContinuePropagation

    pyro_errors = sys.modules["pyrogram.errors"]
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

    if not hasattr(pyro_enums, "MessageEntityType") or isinstance(pyro_enums.MessageEntityType, MagicMock):
        class MockMessageEntityType:
            MENTION = "mention"
            TEXT_MENTION = "text_mention"
            URL = "url"
            TEXT_LINK = "text_link"
        pyro_enums.MessageEntityType = MockMessageEntityType

    pyro_types = sys.modules["pyrogram.types"]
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

    type_names = ["User", "Chat", "Message", "CallbackQuery", "InlineKeyboardButton", "InlineKeyboardMarkup"]
    for t_name in type_names:
        if not hasattr(pyro_types, t_name) or isinstance(getattr(pyro_types, t_name), MagicMock):
            setattr(pyro_types, t_name, make_dummy_type(t_name))

setup_mocks()

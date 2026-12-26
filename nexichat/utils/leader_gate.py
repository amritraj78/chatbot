"""Central handler-level leader gate for Pyrogram/Kurigram handlers (standby zero-side-effect + crisis safety)."""

from __future__ import annotations

import functools
import inspect
import logging
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

LEADER_GATE_DECORATOR_METHODS: Tuple[str, ...] = (
    "on_message",
    "on_callback_query",
    "on_edited_message",
    "on_chat_member_updated",
    "on_chat_join_request",
    "on_deleted_messages",
    "on_raw_update",
    "on_inline_query",
    "on_user_status",
    "on_story",
)

# Chatbot conversational handlers allowed to run the crisis-only fallback path on standby
# (ONLY if no leader has claimed/delivered the crisis reply — never suppresses crisis, never duplicates).
_CRISIS_FALLBACK_HANDLERS = frozenset({
    "auto_chatbot_listener",
    "edited_chatbot_listener",
    "handle_business_dm",
    "handle_edited_business_dm",
    "handle_main_business_dm",
    "handle_edited_main_business_dm",
})

def _extract_client_and_update(args: Tuple[Any, ...], kwargs: Dict[str, Any]) -> Tuple[Any, Any]:
    client = args[0] if len(args) >= 1 else kwargs.get("client")
    update = args[1] if len(args) >= 2 else (kwargs.get("message") or kwargs.get("callback_query") or kwargs.get("update"))
    return client, update


def _extract_log_ids(client: Any, update: Any) -> Tuple[int, int, int]:
    bot_id = getattr(getattr(client, "me", None), "id", 0) or 0
    chat_obj = getattr(update, "chat", None)
    if chat_obj is None:
        msg_obj = getattr(update, "message", None)
        chat_obj = getattr(msg_obj, "chat", None)
    chat_id = getattr(chat_obj, "id", 0) or 0
    user_id = getattr(getattr(update, "from_user", None), "id", 0) or 0
    return int(bot_id or 0), int(chat_id or 0), int(user_id or 0)


async def _maybe_deliver_standby_crisis_fallback(
    func: Callable[..., Any],
    client: Any,
    update: Any,
) -> bool:
    """If standby receives a genuine user crisis message and no leader claimed it, deliver Tele-MANAS 14416 once."""
    fname = getattr(func, "__name__", "")
    if fname not in _CRISIS_FALLBACK_HANDLERS or update is None:
        return False
    try:
        from nexichat.utils.tg_compat import get_msg_text, is_bot_or_automated_sender

        if getattr(update, "outgoing", False):
            return False
        if is_bot_or_automated_sender(update):
            return False
        raw_text = get_msg_text(update)
        if not raw_text:
            return False
        from nexichat.ai.safety_guards import detect_self_harm_crisis

        if not detect_self_harm_crisis(raw_text):
            return False
        from pyrogram.enums import ChatType
        from nexichat.ai.chat_flow import send_immediate_crisis_reply

        bot_id = getattr(getattr(client, "me", None), "id", 0) or 0
        uid = getattr(getattr(update, "from_user", None), "id", 0) or 0
        is_priv = getattr(getattr(update, "chat", None), "type", None) == ChatType.PRIVATE
        await send_immediate_crisis_reply(
            client,
            update,
            raw_text,
            bot_id=bot_id,
            is_private=is_priv,
            user_id=uid,
        )
        return True
    except Exception:
        logger.debug("Standby crisis fallback notice", exc_info=True)
        return False


def wrap_handler_with_leader_gate(
    func: Callable[..., Any],
    *,
    event_type: str = "message",
) -> Callable[..., Any]:
    """Wrap any Pyrogram handler so standby instances abort before ANY side-effect (with crisis safety)."""
    if getattr(func, "_nexi_leader_gated", False) is True:
        return func

    is_coro = inspect.iscoroutinefunction(func)
    handler_mod = getattr(func, "__module__", __name__) or __name__

    if is_coro:
        @functools.wraps(func)
        async def _leader_gated_async(*args: Any, **kwargs: Any) -> Any:
            from nexichat.utils.tg_compat import is_instance_leader_for_reply, log_gate_reject

            if is_instance_leader_for_reply():
                return await func(*args, **kwargs)
            client, update = _extract_client_and_update(args, kwargs)
            if event_type in ("on_message", "on_edited_message", "message"):
                if await _maybe_deliver_standby_crisis_fallback(func, client, update):
                    return None
            bot_id, chat_id, user_id = _extract_log_ids(client, update)
            log_gate_reject(
                logging.getLogger(handler_mod),
                "leader_standby",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason="standby",
            )
            return None

        wrapped: Any = _leader_gated_async
    else:
        @functools.wraps(func)
        def _leader_gated_sync(*args: Any, **kwargs: Any) -> Any:
            from nexichat.utils.tg_compat import is_instance_leader_for_reply, log_gate_reject

            if is_instance_leader_for_reply():
                return func(*args, **kwargs)
            client, update = _extract_client_and_update(args, kwargs)
            bot_id, chat_id, user_id = _extract_log_ids(client, update)
            log_gate_reject(
                logging.getLogger(handler_mod),
                "leader_standby",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason="standby",
            )
            return None

        wrapped = _leader_gated_sync

    wrapped._nexi_leader_gated = True
    wrapped._nexi_leader_gate_event = str(event_type)
    return wrapped


def _make_gated_decorator_method(orig_method: Any, method_name: str) -> Any:
    """Wrap a Pyrogram on_* decorator factory so every decorated handler is centrally leader-gated."""
    if getattr(orig_method, "_nexi_leader_gate_patched", False) is True:
        return orig_method

    @functools.wraps(orig_method)
    def _gated_on_event(*d_args: Any, **d_kwargs: Any) -> Any:
        raw_decorator = orig_method(*d_args, **d_kwargs)
        if not callable(raw_decorator):
            return raw_decorator

        def _apply_and_wrap(func: Callable[..., Any]) -> Callable[..., Any]:
            gated_fn = wrap_handler_with_leader_gate(func, event_type=method_name)
            res = raw_decorator(gated_fn)
            if callable(res) and getattr(res, "_nexi_leader_gated", False) is not True:
                return gated_fn
            return res if callable(res) else gated_fn

        return _apply_and_wrap

    _gated_on_event._nexi_leader_gate_patched = True  # type: ignore[attr-defined]
    return _gated_on_event


def install_central_leader_gate(
    client_cls: Optional[type] = None,
    client_instance: Any = None,
) -> None:
    """Idempotently install the central handler-level leader gate on Client class and/or instance."""
    if client_cls is not None:
        for mname in LEADER_GATE_DECORATOR_METHODS:
            raw = client_cls.__dict__.get(mname)
            if raw is None:
                raw = getattr(client_cls, mname, None)
            if raw is None or getattr(raw, "_nexi_leader_gate_patched", False) is True:
                continue
            if isinstance(raw, staticmethod):
                inner = raw.__func__
                if getattr(inner, "_nexi_leader_gate_patched", False) is True:
                    continue
                setattr(client_cls, mname, staticmethod(_make_gated_decorator_method(inner, mname)))
            elif isinstance(raw, classmethod):
                inner = raw.__func__
                if getattr(inner, "_nexi_leader_gate_patched", False) is True:
                    continue
                setattr(client_cls, mname, classmethod(_make_gated_decorator_method(inner, mname)))
            elif callable(raw):
                setattr(client_cls, mname, _make_gated_decorator_method(raw, mname))

    if client_instance is not None:
        inst_dict = getattr(client_instance, "__dict__", {}) or {}
        for mname in LEADER_GATE_DECORATOR_METHODS:
            bound = getattr(client_instance, mname, None)
            if bound is None or getattr(bound, "_nexi_leader_gate_patched", False) is True:
                continue
            # Only skip when the instance inherits a patched class method (not when shadowed in __dict__)
            if mname not in inst_dict:
                cls_attr = getattr(type(client_instance), mname, None)
                if getattr(cls_attr, "_nexi_leader_gate_patched", False) is True:
                    continue
            setattr(client_instance, mname, _make_gated_decorator_method(bound, mname))

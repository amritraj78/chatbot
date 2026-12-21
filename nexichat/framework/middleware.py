"""NexiCore Framework — Composable Async Middleware Pipeline & Command Decorator."""

from __future__ import annotations

import functools
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("nexichat.framework.middleware")


@dataclass
class MiddlewareContext:
    """Per-invocation execution context passed through the middleware chain."""

    command: str
    plugin_name: str = "core"
    user_id: int = 0
    chat_id: int = 0
    started_mono: float = field(default_factory=time.monotonic)
    blocked: bool = False
    block_reason: str = ""
    error: Optional[Exception] = None
    extras: Dict[str, Any] = field(default_factory=dict)


class BaseMiddleware:
    """Base middleware interface with before/after/on_error hooks."""

    name: str = "base"

    async def before(self, ctx: MiddlewareContext) -> bool:
        """Return False to short-circuit execution."""
        return True

    async def after(self, ctx: MiddlewareContext, latency_ms: float) -> None:
        return None

    async def on_error(self, ctx: MiddlewareContext, ex: Exception) -> bool:
        """Return True if the error was safely suppressed and should not propagate."""
        return False


class RateLimitMiddleware(BaseMiddleware):
    """Per-(user, command) lightweight cooldown guard with bounded memory."""

    name = "rate_limit"

    def __init__(self, default_cooldown_s: float = 0.0, max_entries: int = 2000):
        self.default_cooldown_s = max(0.0, float(default_cooldown_s))
        self.max_entries = max(100, int(max_entries))
        self._last_seen: Dict[str, float] = {}
        self.blocked_count: int = 0

    async def before(self, ctx: MiddlewareContext) -> bool:
        cooldown = float(ctx.extras.get("rate_limit_s", self.default_cooldown_s) or 0.0)
        if cooldown <= 0.0 or not ctx.user_id:
            return True
        now = time.monotonic()
        key = f"{ctx.user_id}:{ctx.command}"
        prev = self._last_seen.get(key)
        if prev is not None and (now - prev) < cooldown:
            ctx.blocked = True
            ctx.block_reason = f"rate_limited ({cooldown:.1f}s)"
            self.blocked_count += 1
            return False
        if len(self._last_seen) >= self.max_entries:
            # Trim oldest 25% cheaply
            for k in list(self._last_seen.keys())[: self.max_entries // 4]:
                self._last_seen.pop(k, None)
        self._last_seen[key] = now
        return True


class TelemetryMiddleware(BaseMiddleware):
    """Records command latency & success/error into PluginRegistry and Pillar 11 Command Evolution."""

    name = "telemetry"

    def __init__(self) -> None:
        self.total_calls: int = 0
        self.total_errors: int = 0

    async def after(self, ctx: MiddlewareContext, latency_ms: float) -> None:
        self.total_calls += 1
        try:
            from nexichat.framework.registry import plugin_registry

            plug = plugin_registry.get_plugin(ctx.plugin_name)
            if plug is not None:
                plug.record_call(latency_ms=latency_ms, ok=True)
        except Exception:
            pass
        try:
            from nexichat.healing.command_evolution import record_command_outcome

            record_command_outcome(ctx.command, latency_ms=latency_ms, ok=True)
        except Exception:
            pass

    async def on_error(self, ctx: MiddlewareContext, ex: Exception) -> bool:
        self.total_calls += 1
        self.total_errors += 1
        latency_ms = (time.monotonic() - ctx.started_mono) * 1000.0
        try:
            from nexichat.framework.registry import plugin_registry

            plug = plugin_registry.get_plugin(ctx.plugin_name)
            if plug is not None:
                plug.record_call(latency_ms=latency_ms, ok=False, error=ex)
        except Exception:
            pass
        try:
            from nexichat.healing.command_evolution import record_command_outcome

            record_command_outcome(ctx.command, latency_ms=latency_ms, ok=False, error=str(ex)[:80])
        except Exception:
            pass
        return False


class SafeErrorBoundaryMiddleware(BaseMiddleware):
    """Suppresses non-retryable Telegram send/permission RPCErrors so handlers never crash the dispatcher."""

    name = "safe_error_boundary"

    def __init__(self) -> None:
        self.suppressed_count: int = 0

    async def on_error(self, ctx: MiddlewareContext, ex: Exception) -> bool:
        try:
            from nexichat.utils.tg_compat import _is_non_retryable_telegram_send_error

            if _is_non_retryable_telegram_send_error(ex):
                self.suppressed_count += 1
                logger.debug(
                    "Framework error boundary suppressed non-retryable Telegram error in /%s: %s",
                    ctx.command,
                    ex,
                )
                return True
        except Exception:
            pass
        return False


class MiddlewarePipeline:
    """Executes an ordered list of BaseMiddleware layers around any async handler."""

    def __init__(self, middlewares: Optional[List[BaseMiddleware]] = None):
        self._middlewares: List[BaseMiddleware] = list(middlewares or [])

    def add(self, mw: BaseMiddleware) -> None:
        if all(existing.name != mw.name for existing in self._middlewares):
            self._middlewares.append(mw)

    def get_names(self) -> List[str]:
        return [m.name for m in self._middlewares]

    async def run_pipeline(
        self,
        ctx: MiddlewareContext,
        handler: Callable[..., Awaitable[Any]],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        for mw in self._middlewares:
            if not await mw.before(ctx):
                return None

        try:
            result = await handler(*args, **kwargs)
        except Exception as ex:
            ctx.error = ex
            suppressed = False
            for mw in reversed(self._middlewares):
                if await mw.on_error(ctx, ex):
                    suppressed = True
            if suppressed:
                return None
            raise

        latency_ms = (time.monotonic() - ctx.started_mono) * 1000.0
        for mw in reversed(self._middlewares):
            await mw.after(ctx, latency_ms)
        return result


default_pipeline = MiddlewarePipeline(
    [
        RateLimitMiddleware(default_cooldown_s=0.0),
        TelemetryMiddleware(),
        SafeErrorBoundaryMiddleware(),
    ]
)


def framework_command(
    command: str,
    *,
    plugin: str = "core",
    rate_limit_s: float = 0.0,
    pipeline: Optional[MiddlewarePipeline] = None,
) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
    """Decorator wrapping a Telegram command handler with NexiCore rate-limiting, telemetry & error boundary."""
    active_pipeline = pipeline or default_pipeline

    def decorator(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            user_id = 0
            chat_id = 0
            for arg in args:
                fu = getattr(arg, "from_user", None)
                ch = getattr(arg, "chat", None)
                if fu is not None and getattr(fu, "id", None):
                    user_id = int(fu.id)
                if ch is not None and getattr(ch, "id", None):
                    chat_id = int(ch.id)
                if user_id or chat_id:
                    break
            ctx = MiddlewareContext(
                command=command,
                plugin_name=plugin,
                user_id=user_id,
                chat_id=chat_id,
                extras={"rate_limit_s": rate_limit_s},
            )
            return await active_pipeline.run_pipeline(ctx, fn, *args, **kwargs)

        return wrapper

    return decorator

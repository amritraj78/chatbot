"""NexiCore v4.0 — Default Plug-and-Play Stage Registry & Human-Readable Architecture Map."""

from __future__ import annotations

from typing import Dict, Optional

from nexichat.brain.contracts import BrainStageSpec, BrainTurnInput, BrainTurnOutput
from nexichat.brain.pipeline import NexiBrainPipeline


BRAIN_MODULE_MAP: Dict[str, str] = {
    "signal_and_pyramid": "User mood, family, IST daily routine, known slots & 3-Level Pyramid Memory",
    "context_hint_builder": "Builds 1-line DM-safe [UserGraph] context hint + do_not_repeat locks",
    "vector_offline_recall": "Self-learning Hinglish subword cosine Q&A recall with stranger privacy",
    "pyramid_offline_recall": "Level-2 Episode Summary recall + trusted IST routine/family check-ins",
    "cooldown_topic_locker": "Locks routine topics (khana/chai/city/sleep) after Anshika asks them",
    "online_to_offline_learner": "Teaches SemanticVectorIndex from verified online AI replies",
}


def _stage_signal_and_pyramid(turn: BrainTurnInput, _out: BrainTurnOutput) -> None:
    if not turn.user_id or not turn.user_text:
        return
    from nexichat.database.nextgen_storage import user_graph_store
    user_graph_store.record_interaction_signal(
        turn.user_id,
        user_text=turn.user_text,
        user_name=turn.user_name,
        group_title=turn.group_title,
        is_group=turn.is_group,
        now_ts=turn.now_ts,
        bot_id=int(getattr(turn, "bot_id", 0) or 0),
    )


def _stage_context_hint_builder(turn: BrainTurnInput, out: BrainTurnOutput) -> None:
    if not turn.user_id:
        return
    from nexichat.database.nextgen_storage import user_graph_store
    _bid = int(getattr(turn, "bot_id", 0) or 0)
    out.context_hint = user_graph_store.build_compact_context_hint(
        turn.user_id,
        is_group=turn.is_group,
        now_ts=turn.now_ts,
        bot_id=_bid,
    )
    out.locked_topics = user_graph_store.get_locked_topics(turn.user_id, now_ts=turn.now_ts, bot_id=_bid)


def _stage_vector_offline_recall(turn: BrainTurnInput) -> Optional[str]:
    if not turn.user_id:
        return None
    from nexichat.database.nextgen_storage import semantic_vector_index, user_graph_store
    cand = semantic_vector_index.retrieve_best_offline_reply(
        turn.user_id,
        turn.user_text,
        rel_stage=turn.rel_stage,
        lang=turn.lang,
        exclude_replies=turn.recent_bot_replies,
        bot_id=int(getattr(turn, "bot_id", 0) or 0),
        scope="group" if turn.is_group else "dm",
    )
    if cand and not user_graph_store.is_reply_repeating_locked_topic(turn.user_id or 0, cand, now_ts=turn.now_ts):
        return cand
    return None


def _stage_pyramid_offline_recall(turn: BrainTurnInput) -> Optional[str]:
    if not turn.user_id:
        return None
    from nexichat.database.nextgen_storage import user_graph_store
    return user_graph_store.recall_pyramid_offline_reply(
        turn.user_id,
        turn.user_text,
        rel_stage=turn.rel_stage,
        exclude_replies=turn.recent_bot_replies,
        now_ts=turn.now_ts,
        bot_id=int(getattr(turn, "bot_id", 0) or 0),
    )


def _stage_cooldown_topic_locker(turn: BrainTurnInput, final_reply: str, _is_online_ai: bool) -> None:
    if not turn.user_id or not final_reply:
        return
    from nexichat.database.nextgen_storage import user_graph_store
    user_graph_store.record_bot_reply_topics(turn.user_id, final_reply, now_ts=turn.now_ts, bot_id=int(getattr(turn, "bot_id", 0) or 0))


def _stage_online_to_offline_learner(turn: BrainTurnInput, final_reply: str, is_online_ai: bool) -> None:
    if not is_online_ai or not turn.user_id or not turn.user_text or not final_reply:
        return
    from nexichat.database.nextgen_storage import semantic_vector_index
    semantic_vector_index.learn_qa_pair(
        turn.user_id,
        turn.user_text,
        final_reply,
        rel_stage=turn.rel_stage,
        lang=turn.lang,
        bot_id=int(getattr(turn, "bot_id", 0) or 0),
        scope="group" if turn.is_group else "dm",
    )


def build_default_brain_pipeline() -> NexiBrainPipeline:
    """Assemble the default NexiCore v4.0 fault-isolated micro-kernel pipeline."""
    pipe = NexiBrainPipeline()
    pipe.register_stage(BrainStageSpec(
        name="signal_and_pyramid",
        phase="pre_reply",
        handler=_stage_signal_and_pyramid,
        description=BRAIN_MODULE_MAP["signal_and_pyramid"],
    ))
    pipe.register_stage(BrainStageSpec(
        name="context_hint_builder",
        phase="pre_reply",
        handler=_stage_context_hint_builder,
        description=BRAIN_MODULE_MAP["context_hint_builder"],
    ))
    pipe.register_stage(BrainStageSpec(
        name="vector_offline_recall",
        phase="offline_recall",
        handler=_stage_vector_offline_recall,
        description=BRAIN_MODULE_MAP["vector_offline_recall"],
    ))
    pipe.register_stage(BrainStageSpec(
        name="pyramid_offline_recall",
        phase="offline_recall",
        handler=_stage_pyramid_offline_recall,
        description=BRAIN_MODULE_MAP["pyramid_offline_recall"],
    ))
    pipe.register_stage(BrainStageSpec(
        name="cooldown_topic_locker",
        phase="post_reply",
        handler=_stage_cooldown_topic_locker,
        description=BRAIN_MODULE_MAP["cooldown_topic_locker"],
    ))
    pipe.register_stage(BrainStageSpec(
        name="online_to_offline_learner",
        phase="post_reply",
        handler=_stage_online_to_offline_learner,
        description=BRAIN_MODULE_MAP["online_to_offline_learner"],
    ))
    return pipe


nexi_brain_pipeline = build_default_brain_pipeline()

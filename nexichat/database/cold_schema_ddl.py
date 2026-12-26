"""Static SQLite DDL definitions for Cold Store tables & indexes (micro-modular schema)."""

from __future__ import annotations

COLD_TABLE_DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS cold_replies (
        word TEXT NOT NULL,
        word_norm TEXT NOT NULL,
        word_skel TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'group',
        priority INTEGER NOT NULL DEFAULT 1,
        score INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (word, content)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_qa (
        q_norm TEXT PRIMARY KEY,
        q_raw TEXT NOT NULL,
        a TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS quarantine_replies (
        word_norm TEXT NOT NULL,
        content TEXT NOT NULL,
        word TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'group',
        hits INTEGER NOT NULL DEFAULT 1,
        updated_at REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (word_norm, content)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_timeline (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scope TEXT NOT NULL,
        user_id INTEGER NOT NULL DEFAULT 0,
        chat_id INTEGER NOT NULL DEFAULT 0,
        bot_id TEXT NOT NULL DEFAULT 'main',
        role TEXT NOT NULL,
        sender_name TEXT NOT NULL DEFAULT '',
        chat_title TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL,
        norm_text TEXT NOT NULL DEFAULT '',
        ts REAL NOT NULL,
        day_key TEXT NOT NULL,
        source_msg_id INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_digests (
        scope TEXT NOT NULL,
        entity_id INTEGER NOT NULL,
        bot_id TEXT NOT NULL DEFAULT 'main',
        day_key TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        highlights TEXT NOT NULL DEFAULT '',
        keywords TEXT NOT NULL DEFAULT '',
        msg_count INTEGER NOT NULL DEFAULT 0,
        updated_ts REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (scope, entity_id, bot_id, day_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_self_learning (
        user_id INTEGER PRIMARY KEY,
        pos_count INTEGER NOT NULL DEFAULT 0,
        neg_count INTEGER NOT NULL DEFAULT 0,
        prefer_length TEXT NOT NULL DEFAULT 'auto',
        preferred_tone TEXT NOT NULL DEFAULT 'auto',
        last_issue TEXT NOT NULL DEFAULT '',
        issue_until REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_self_learning_scoped (
        user_id INTEGER NOT NULL,
        bot_id TEXT NOT NULL DEFAULT 'main',
        pos_count INTEGER NOT NULL DEFAULT 0,
        neg_count INTEGER NOT NULL DEFAULT 0,
        prefer_length TEXT NOT NULL DEFAULT 'auto',
        preferred_tone TEXT NOT NULL DEFAULT 'auto',
        last_issue TEXT NOT NULL DEFAULT '',
        issue_until REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, bot_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_learning_metrics (
        metric_key TEXT PRIMARY KEY,
        metric_val INTEGER NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tg_retry_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        op_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        created_ts REAL NOT NULL,
        next_retry_ts REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS userbot_acl (
        bot_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        updated_at REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (bot_id, user_id, role)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS userbot_contact_memory (
        user_id INTEGER PRIMARY KEY,
        msg_count INTEGER NOT NULL DEFAULT 0,
        stage TEXT NOT NULL DEFAULT 'new',
        topics_json TEXT NOT NULL DEFAULT '[]',
        script_pref TEXT NOT NULL DEFAULT 'hinglish',
        emoji_pref TEXT NOT NULL DEFAULT 'light',
        last_event TEXT NOT NULL DEFAULT '',
        last_event_ts REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_semantic_memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        scope TEXT NOT NULL DEFAULT 'dm',
        chat_id INTEGER NOT NULL DEFAULT 0,
        bot_id TEXT NOT NULL DEFAULT 'main',
        text TEXT NOT NULL,
        concepts TEXT NOT NULL DEFAULT '',
        vec_json TEXT NOT NULL,
        importance REAL NOT NULL DEFAULT 1.0,
        ts REAL NOT NULL
    )
    """,
    """CREATE TABLE IF NOT EXISTS cold_relationship_state (
        bot_id TEXT NOT NULL DEFAULT '0', user_id INTEGER NOT NULL,
        score INTEGER NOT NULL DEFAULT 0, dm_turns INTEGER NOT NULL DEFAULT 0,
        group_turns INTEGER NOT NULL DEFAULT 0, last_mood TEXT NOT NULL DEFAULT 'chill',
        top_concepts TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (bot_id, user_id)
    )""",
    """
    CREATE TABLE IF NOT EXISTS cold_proactive_checkins (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        bot_id INTEGER NOT NULL DEFAULT 0,
        user_name TEXT NOT NULL DEFAULT 'Friend',
        event_type TEXT NOT NULL,
        event_text TEXT NOT NULL,
        due_ts REAL NOT NULL,
        sent INTEGER NOT NULL DEFAULT 0,
        created_ts REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_evolution_meta (
        k TEXT PRIMARY KEY,
        v TEXT NOT NULL,
        updated_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cold_lifetime_summaries (
        scope TEXT NOT NULL,
        entity_id INTEGER NOT NULL,
        bot_id TEXT NOT NULL DEFAULT 'main',
        summary_text TEXT NOT NULL DEFAULT '',
        total_days INTEGER NOT NULL DEFAULT 0,
        updated_ts REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (scope, entity_id, bot_id)
    )
    """,
    """CREATE TABLE IF NOT EXISTS cold_rolling_archive (
        scope TEXT NOT NULL, entity_id INTEGER NOT NULL, bot_id TEXT NOT NULL DEFAULT 'main',
        day_key TEXT NOT NULL, summary_text TEXT NOT NULL DEFAULT '',
        msg_count INTEGER NOT NULL DEFAULT 0, archived_ts REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (scope, entity_id, bot_id, day_key)
    )""",
    """CREATE TABLE IF NOT EXISTS cold_expired_archive (
        id INTEGER PRIMARY KEY AUTOINCREMENT, source_table TEXT NOT NULL,
        orig_id INTEGER NOT NULL DEFAULT 0, scope TEXT NOT NULL DEFAULT 'dm',
        entity_id INTEGER NOT NULL DEFAULT 0, bot_id TEXT NOT NULL DEFAULT 'main',
        day_key TEXT NOT NULL DEFAULT '', payload_json TEXT NOT NULL,
        archived_ts REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS cold_checkin_prefs (
        bot_id INTEGER NOT NULL DEFAULT 0, user_id INTEGER NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1, last_sent_ts REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0, PRIMARY KEY (bot_id, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS cold_relationship_profiles (
        user_id INTEGER NOT NULL, bot_id TEXT NOT NULL DEFAULT 'main',
        level TEXT NOT NULL DEFAULT 'unknown', interaction_count INTEGER NOT NULL DEFAULT 0,
        quality_score REAL NOT NULL DEFAULT 0.0, mutual_familiarity REAL NOT NULL DEFAULT 0.0,
        consistency_days_json TEXT NOT NULL DEFAULT '[]', explicit_preference TEXT NOT NULL DEFAULT '',
        updated_ts REAL NOT NULL DEFAULT 0, PRIMARY KEY (user_id, bot_id)
    )""",
    """CREATE TABLE IF NOT EXISTS cold_comfort_boundaries (
        user_id INTEGER NOT NULL, bot_id TEXT NOT NULL DEFAULT 'main',
        topic TEXT NOT NULL, comfort_state TEXT NOT NULL DEFAULT 'neutral',
        opt_out INTEGER NOT NULL DEFAULT 0, strikes INTEGER NOT NULL DEFAULT 0,
        reason TEXT NOT NULL DEFAULT '', updated_ts REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, bot_id, topic)
    )""",
    """CREATE TABLE IF NOT EXISTS cold_emotional_context (
        user_id INTEGER NOT NULL, bot_id TEXT NOT NULL DEFAULT 'main',
        detected_emotion TEXT NOT NULL DEFAULT 'neutral', confidence REAL NOT NULL DEFAULT 0.5,
        evidence_type TEXT NOT NULL DEFAULT 'ambiguous_text', conversation_context TEXT NOT NULL DEFAULT 'casual',
        recommended_tone TEXT NOT NULL DEFAULT 'neutral', updated_ts REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, bot_id)
    )""",
    """CREATE TABLE IF NOT EXISTS cold_personality_prefs (
        scope_key TEXT PRIMARY KEY, profile_name TEXT NOT NULL DEFAULT 'warm_anshika',
        custom_json TEXT NOT NULL DEFAULT '{}', updated_ts REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS cold_sync_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT, collection_name TEXT NOT NULL,
        entity_key TEXT NOT NULL, payload_json TEXT NOT NULL,
        idempotency_key TEXT UNIQUE, synced INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0, created_ts REAL NOT NULL DEFAULT 0,
        synced_ts REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS cold_dm_forgets (
        scope_key TEXT PRIMARY KEY, bot_id TEXT NOT NULL DEFAULT 'main',
        user_id INTEGER NOT NULL DEFAULT 0, forgotten_at REAL NOT NULL DEFAULT 0
    )""",
)

COLD_INDEX_DDL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_cold_replies_norm ON cold_replies(word_norm)",
    "CREATE INDEX IF NOT EXISTS idx_cold_replies_skel ON cold_replies(word_skel)",
    "CREATE INDEX IF NOT EXISTS idx_cold_qa_raw ON cold_qa(q_raw)",
    "CREATE INDEX IF NOT EXISTS idx_cold_tl_user_scope_ts ON cold_timeline(scope, user_id, bot_id, ts)",
    "CREATE INDEX IF NOT EXISTS idx_cold_tl_chat_ts ON cold_timeline(scope, chat_id, bot_id, ts)",
    "CREATE INDEX IF NOT EXISTS idx_cold_tl_ts ON cold_timeline(ts)",
    "CREATE INDEX IF NOT EXISTS idx_cold_tl_norm ON cold_timeline(norm_text)",
    "CREATE INDEX IF NOT EXISTS idx_cold_tl_dedup ON cold_timeline(scope, user_id, chat_id, bot_id, ts)",
    "CREATE INDEX IF NOT EXISTS idx_quarantine_updated ON quarantine_replies(updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_cold_digests_updated ON cold_digests(updated_ts)",
    "CREATE INDEX IF NOT EXISTS idx_cold_sl_updated ON cold_self_learning(updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_tg_retry_created ON tg_retry_queue(created_ts)",
    "CREATE INDEX IF NOT EXISTS idx_cold_sem_user_ts ON cold_semantic_memories(user_id, ts DESC)",
    "CREATE INDEX IF NOT EXISTS idx_cold_checkin_due ON cold_proactive_checkins(sent, due_ts)",
    "CREATE INDEX IF NOT EXISTS idx_cold_checkin_user_sent ON cold_proactive_checkins(user_id, sent)",
    "CREATE INDEX IF NOT EXISTS idx_userbot_acl_bot_role ON userbot_acl(bot_id, role)",
    "CREATE INDEX IF NOT EXISTS idx_cold_replies_source ON cold_replies(source)",
    "CREATE INDEX IF NOT EXISTS idx_userbot_contact_updated ON userbot_contact_memory(updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_cold_rolling_archive_entity ON cold_rolling_archive(scope, entity_id, bot_id, day_key DESC)",
    "CREATE INDEX IF NOT EXISTS idx_cold_rel_updated ON cold_relationship_state(updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_cold_lifetime_updated ON cold_lifetime_summaries(updated_ts DESC)",
    "CREATE INDEX IF NOT EXISTS idx_cold_checkin_prefs_enabled ON cold_checkin_prefs(enabled, last_sent_ts)",
    "CREATE INDEX IF NOT EXISTS idx_cold_comfort_user ON cold_comfort_boundaries(user_id, bot_id)",
    "CREATE INDEX IF NOT EXISTS idx_cold_rel_prof_updated ON cold_relationship_profiles(updated_ts DESC)",
    "CREATE INDEX IF NOT EXISTS idx_cold_sync_outbox_pending ON cold_sync_outbox(synced, created_ts)",
)

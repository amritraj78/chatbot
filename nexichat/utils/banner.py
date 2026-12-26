# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  CORE BANNER & SYSTEM DIAGNOSTIC REPORT
================================================================================
Is file ka kya kaam hai?
  Ye module bot startup ke waqt professional aesthetic banner aur deployment
  status matrix generate karta hai.
================================================================================
"""

import sys
import platform
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def get_startup_banner(username: Optional[str], owner_id: int, db_mode: str, port: int, workers: int = 8, config_fp: str = "") -> str:
    """Generate aesthetic ASCII startup banner with live runtime metrics."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    os_name = platform.system()
    safe_uname = str(username or "bot").lstrip("@")
    runtime_str = f"Python {py_ver} on {os_name}"
    workers_str = f"Async Workers: {workers} (Koyeb 512MB Optimized)"
    port_str = f"Active on Port {port}"

    banner = (
        "\n"
        "╔═══════════════════════════════════════════════════════════════════════════╗\n"
        f"║{'VIP REACTION & CHATBOT (ANSHIKA)':^75}║\n"
        "║              Copyright (c) 2026 Amrit Raj. All Rights Reserved.           ║\n"
        "╠═══════════════════════════════════════════════════════════════════════════╣\n"
        f"║  • Bot Username   : @{safe_uname:<51} ║\n"
        f"║  • Creator / Sudo : {str(owner_id):<52} ║\n"
        f"║  • Social Handles : Insta: @ex_amrit | Snap: @ex_amrit | TG: @Villanns    ║\n"
        f"║  • Database Engine: {str(db_mode):<52} ║\n"
        + (f"║  • Cluster Cfg FP : {str(config_fp)[:16]:<52} ║\n" if config_fp else "")
        + f"║  • Python Runtime : {runtime_str:<52} ║\n"
        f"║  • Concurrency    : {workers_str:<52} ║\n"
        f"║  • Cloud Watchdog : {'Active (Memory & Disk Auto-Clean Sentinel)':<52} ║\n"
        f"║  • Web Health Srv : {port_str:<52} ║\n"
        f"║  • AI Brain Engine: {'Groq LPU + Gemini + NVIDIA + Pollinations Free AI':<52} ║\n"
        f"║  • Anti-Flood Shield : {'7 grp / 15 dm msgs per 10s Rate Limiter':<49} ║\n"
        "╚═══════════════════════════════════════════════════════════════════════════╝\n"
    )
    return banner


def log_startup_banner(username: Optional[str], owner_id: int, db_mode: str, port: int, workers: int = 8, config_fp: str = ""):
    """Log the aesthetic startup banner to logger."""
    banner = get_startup_banner(username, owner_id, db_mode, port, workers, config_fp=config_fp)
    logger.info(banner)

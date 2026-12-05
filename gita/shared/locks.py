import asyncio
import threading

GSHEET_OPERATION_LOCK = threading.RLock()
SESSION_WATCHDOG_LOCK = asyncio.Lock()
WFM_SYNC_LOCK = asyncio.Lock()
BROWSER_AUTOMATION_LOCK = asyncio.Lock()
BIMA_HYBRID_JOB_LOCK = asyncio.Lock()
KPRO_N8N_JOB_LOCK = asyncio.Lock()

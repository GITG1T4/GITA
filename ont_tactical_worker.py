"""Health only. Real browser/login intentionally requires a later approved adapter."""
from pathlib import Path
from ont_mission.config import Settings
from ont_mission.tactical_worker import Worker
import json

if __name__=='__main__':
    cfg=Settings.from_env()
    print(json.dumps(Worker(cfg.private_root,enabled=cfg.tactical_enabled).health()))

import sys
from datetime import date
sys.path.insert(0, "src")
from rnd_noti.config import load_config
from rnd_noti.sources.registry import create_adapter
from rnd_noti.match import classify_program
cfg = load_config(); src = {s.id: s for s in cfg.sources}
for sid in ["kisia", "mss", "nia_notice", "smtech", "msit"]:
    print(f"===== {sid}", flush=True)
    try:
        for n in create_adapter(src[sid], {}).fetch(date(2026, 11, 23), date(2026, 12, 7)):
            print(n.posted_at, n.deadline, classify_program(n.title, cfg.keywords), "|", n.title)
    except Exception as e: print("ERR", e)

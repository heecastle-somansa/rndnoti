import re, sys
from datetime import date
sys.path.insert(0, "src")
from rnd_noti.config import load_config
from rnd_noti.sources.http import HttpClient
from rnd_noti.sources.registry import create_adapter
from rnd_noti.match import classify_program
cfg = load_config(); src = {s.id: s for s in cfg.sources}
for sid in ["kisia", "mss", "nia_notice", "smtech"]:
    print(f"\n=========== {sid}", flush=True)
    try:
        for n in create_adapter(src[sid], {}).fetch(date(2026, 11, 1), date(2026, 12, 7)):
            print(n.posted_at, n.deadline, classify_program(n.title, cfg.keywords), "|", n.title, "|", n.url[-60:])
    except Exception as e: print("ERR", e)
print("\n=========== msit script")
html = HttpClient().get(src["msit"].url).text
for m in re.finditer(r"REG_DT|NTT_SJ", html):
    seg = html[max(0, m.start()-200):m.start()+250]
    if "<p class" in seg or "<div class" in seg: continue
    print(seg.replace("\n", " ")[:450]); print("--")
for i in range(3):
    m = re.search(rf'id="td_REG_DT_{i}"[^>]*>([^<]*)<', html); print(i, m and m.group(1))

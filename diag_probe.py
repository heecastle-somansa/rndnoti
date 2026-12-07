import re, sys
from datetime import date
sys.path.insert(0, "src")
from rnd_noti.config import load_config
from rnd_noti.sources.http import HttpClient
from rnd_noti.sources.registry import create_adapter
from rnd_noti.sources.custom.msit import parse_list
cfg = load_config(); src = {s.id: s for s in cfg.sources}
print("===== nia_notice")
for n in create_adapter(src["nia_notice"], {}).fetch(date(2026, 11, 1), date(2026, 12, 7)):
    print(n.posted_at, n.deadline, "|", n.title)
html = HttpClient().get(src["msit"].url).text
print("===== msit parse_list", parse_list(html)[:3])
lines = html.splitlines()
for i, l in enumerate(lines):
    if re.search(r"fn_detail\(\d+\)|REG_DT'\+'_[01]'\)\.html\('[^']|td_REG_DT_[01]", l):
        print(i, l.strip()[:300])

import sys, re
sys.path.insert(0, "src")
from bs4 import BeautifulSoup
from html import unescape
from rnd_noti.config import load_config
from rnd_noti.sources.http import HttpClient
src = {s.id: s for s in load_config().sources}
h = HttpClient()
for sid in ["keit_rnd", "keit_demand"]:
    s = src[sid]
    r = h.get(s.url, params={"pageIndex": 1})
    t = r.text
    print("=====", sid, r.status_code, len(t), r.url, "blocked" if "접근 제한" in unescape(t) or "차단" in unescape(t) else "", flush=True)
    soup = BeautifulSoup(t, "html.parser")
    print("rows", len(soup.select(s.selectors["row"])), "title", soup.title.get_text(strip=True) if soup.title else None)
    i = t.find("table_box"); print(t[i-300:i+1500] if i >= 0 else re.sub(r"\s+", " ", unescape(re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", t, flags=re.S)))[:1500])

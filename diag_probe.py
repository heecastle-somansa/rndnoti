import sys
sys.path.insert(0, "src")
from bs4 import BeautifulSoup
from rnd_noti.sources.http import HttpClient
h = HttpClient()
for u in ["https://www.kisa.or.kr/408", "https://www.kisa.or.kr/408?page=2"]:
    r = h.get(u); s = BeautifulSoup(r.text, "html.parser")
    print("=====", u, r.status_code, [(t.get("class"), len(t.select("tr"))) for t in s.select("table")], flush=True)
    for tr in s.select("table tr")[:14]:
        print("  ", " | ".join(" ".join(td.get_text().split())[:90] for td in tr.select("td,th")), "|", (tr.select_one("a[href]") or {}).get("href", ""))
    if not s.select("table"):
        for a in s.select("a[href*='408']")[:20]: print("  A", a.get("href"), " ".join(a.get_text().split())[:80])

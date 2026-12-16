import re, sys
sys.path.insert(0, "src")
from bs4 import BeautifulSoup
from html import unescape
from rnd_noti.sources.http import HttpClient
h = HttpClient()
def get(u, **kw):
    try:
        r = h.session.get(u, timeout=20, **kw) if hasattr(h, "session") else h.get(u)
        t = r.text
        blocked = "접근 제한" in unescape(t)
        print(f"{r.status_code} len={len(t)} blocked={blocked} {u}", flush=True)
        return r
    except Exception as e:
        print("ERR", u, repr(e)[:150], flush=True)
print("===== cont.kisa variants")
for u in ["https://cont.kisa.or.kr/robots.txt", "https://cont.kisa.or.kr/", "http://cont.kisa.or.kr/advertise/list",
          "https://cont.kisa.or.kr/advertise/list.json", "https://cont.kisa.or.kr/api/advertise/list",
          "https://cont.kisa.or.kr/rss", "https://cont.kisa.or.kr/advertise/view?seq=1"]:
    r = get(u)
r = get("https://cont.kisa.or.kr/advertise/list")
if r is not None:
    print("headers", dict(r.headers))
    txt = re.sub(r"\s+", " ", unescape(re.sub(r"<style.*?</style>|<script.*?</script>|<[^>]+>", " ", r.text, flags=re.S)))
    print("text", txt[:700])
print("===== kisa.or.kr menu")
r = get("https://www.kisa.or.kr/401")
s = BeautifulSoup(r.text, "html.parser")
seen = set()
for a in s.select("a[href]"):
    href, t = a["href"], " ".join(a.get_text().split())
    if re.match(r"^/\d{3,4}$", href) and href not in seen and t:
        seen.add(href); print(href, t)
print("===== rss/other")
for u in ["https://www.kisa.or.kr/rss", "https://www.kisa.or.kr/402", "https://www.kisa.or.kr/404"]:
    get(u)
print("===== bizinfo/iris search KISA")
r = get("https://www.bizinfo.go.kr/web/lay1/bbs/S1T122C128/AS/74/list.do?schJrsdCodeTy=&schWntyAt=&schAreaDetailCodes=&schEndAt=N&orderGb=&preKeywords=&condition=searchPblancNm&condition1=AND&keyword=%ED%95%9C%EA%B5%AD%EC%9D%B8%ED%84%B0%EB%84%B7%EC%A7%84%ED%9D%A5%EC%9B%90")
if r is not None:
    s = BeautifulSoup(r.text, "html.parser")
    for tr in s.select("table tbody tr")[:15]:
        print("  ", " | ".join(" ".join(td.get_text().split())[:60] for td in tr.select("td")))

import re, sys
from datetime import date
from bs4 import BeautifulSoup
sys.path.insert(0, "src")
from rnd_noti.config import load_config
from rnd_noti.sources.http import HttpClient
from rnd_noti.sources.registry import create_adapter
from rnd_noti.match import classify_program
h = HttpClient()
cfg = load_config()
src = {s.id: s for s in cfg.sources}

def txt(url, method="get", data=None):
    r = h.post(url, data) if method == "post" else h.get(url)
    if not r.encoding or r.encoding.lower() == "iso-8859-1": r.encoding = r.apparent_encoding
    return r.text

def body_lines(html, pat=r"기간|마감|접수|~"):
    t = BeautifulSoup(html, "html.parser").get_text("\n", strip=True)
    return [l for l in t.splitlines() if re.search(pat, l)][:25]

def section(name): print(f"\n=========== {name} ===========", flush=True)

for sid in ["kisia", "smtech", "mss"]:
    section(sid)
    try:
        a = create_adapter(src[sid], {})
        ns = a.fetch(date(2026, 11, 1), date(2026, 12, 7))
        for n in ns[:30]:
            print(n.posted_at, n.deadline, classify_program(n.title, cfg.keywords), "|", n.title, "|", n.url)
        for n in ns[:2] + [x for x in ns if "S02847" in x.url or "창업중심" in x.title or "홈페이지" in x.title][:2]:
            print("--- detail", n.url)
            try:
                for l in body_lines(txt(n.url)): print("   ", l[:160])
            except Exception as e: print("   ERR", e)
    except Exception as e:
        print("ERR", e)

section("smtech S02847 detail")
u = "https://www.smtech.go.kr/front/ifg/no/notice02_detail.do?ancmId=S02847&buclCd=S6041&dtlAncmSn=12&schdSe=MO5005&aplySn=1&pageIndex=1"
try:
    html = txt(u)
    print("\n".join(l[:160] for l in BeautifulSoup(html, "html.parser").get_text("\n", strip=True).splitlines()[:120]))
except Exception as e: print("ERR", e)

section("smtech list raw rows p1-5")
for p in range(1, 6):
    try:
        html = txt(src["smtech"].url, "post", {"pageIndex": p})
        s = BeautifulSoup(html, "html.parser")
        for tr in s.select("table.tbl_type01 tbody tr"):
            print(p, " | ".join(td.get_text(" ", strip=True)[:70] for td in tr.select("td")))
    except Exception as e: print("ERR", e)

section("nia 99835")
try:
    html = txt("https://www.nia.or.kr/site/nia_kor/ex/bbs/List.do?cbIdx=99835")
    s = BeautifulSoup(html, "html.parser")
    rows = s.select("li:has(> a[onclick*=doBbsFView])")
    print("rows", len(rows))
    for r in rows[:3]: print(str(r)[:900])
    if not rows:
        i = html.find("doBbsFView"); print(html[max(0,i-1500):i+1500])
except Exception as e: print("ERR", e)

section("msit")
try:
    html = txt(src["msit"].url)
    print("len", len(html), "fn_detail" in html, "NTT_SJ" in html)
    i = html.find("board_list"); print(html[i:i+3000] if i >= 0 else html[:3000])
    for m in re.finditer(r"fn_detail|nttSeqNo", html):
        print(html[max(0,m.start()-300):m.start()+400]); break
    try:
        a = create_adapter(src["msit"], {}); print([(n.posted_at, n.title) for n in a.fetch(date(2026,11,1), date(2026,12,7))][:10])
    except Exception as e: print("adapter ERR", e)
except Exception as e: print("ERR", e)

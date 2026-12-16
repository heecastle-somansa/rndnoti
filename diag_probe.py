import re, sys
sys.path.insert(0, "src")
from bs4 import BeautifulSoup
from rnd_noti.sources.http import HttpClient
h = HttpClient()
def show(url):
    print("=====", url, flush=True)
    try:
        r = h.get(url); print("status", r.status_code, "len", len(r.text), "final", r.url)
        s = BeautifulSoup(r.text, "html.parser")
        tables = s.select("table")
        print("tables", [(t.get("class"), len(t.select("tr"))) for t in tables])
        for tr in s.select("table tr")[:6]: print("  TR", str(tr)[:700].replace("\n", " "))
        if not tables: print(r.text[:3000])
        return r.text
    except Exception as e: print("ERR", repr(e))
show("https://cont.kisa.or.kr/advertise/list")
show("https://cont.kisa.or.kr/advertise/list?page=2")
show("https://www.kisa.or.kr/401")
t = show("https://www.kisa.or.kr/401/form?postSeq=3814&page=1")
if t:
    tx = BeautifulSoup(t, "html.parser").get_text("\n")
    print("\n".join(" ".join(l.split()) for l in tx.splitlines() if l.strip())[:3000])

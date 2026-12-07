import re, sys
sys.path.insert(0, "src")
from bs4 import BeautifulSoup
from rnd_noti.sources.http import HttpClient
h = HttpClient()
html = h.get("https://www.msit.go.kr/bbs/list.do?sCode=user&mPid=121&mId=311").text
open("msit.html", "w").write(html)
for u in ["https://www.nia.or.kr/site/nia_kor/ex/bbs/View.do?cbIdx=99835&bcIdx=30205&parentSeq=30205",
          "https://www.nia.or.kr/site/nia_kor/ex/bbs/View.do?cbIdx=99835&bcIdx=30257&parentSeq=30257",
          "https://www.nia.or.kr/site/nia_kor/ex/bbs/View.do?cbIdx=99835&bcIdx=30173&parentSeq=30173"]:
    t = BeautifulSoup(h.get(u).text, "html.parser").get_text("\n")
    t = BeautifulSoup(t, "html.parser").get_text("\n")
    print("=====", u)
    for l in t.splitlines():
        if re.search(r"기간|마감|~|까지", l) and l.strip(): print("  ", " ".join(l.split())[:200])

"""IRIS 통합 사업공고 전용 어댑터 (type: custom:iris).

IRIS 목록 화면은 자바스크립트로 데이터를 불러온다. 화면이 쓰는 목록 데이터 주소(JSON)를
같은 방식으로 호출한다. robots.txt에서 이 주소는 금지되어 있지 않다(2026-11-11 확인).

- '접수예정'과 '접수중' 탭을 모두 조회한다. 두 탭의 공고는 모두 아직 모집 중이므로 공고일과 관계없이 모두 가져온다
  (메일에서는 수집 기간 안에 게시된 공고만 '신규' 카드, 나머지는 '진행 중' 목록으로 표시).
- options.ministries를 적으면 소관부처(blngGovdSeNm)가 그 부처인 공고만 남긴다(화면의 '소관부처' 필터와 같음).
  '산업통상부'는 '산업통상자원부'로, '범부처'는 데이터의 '다부처'로 표기된 공고도 포함한다.
- 공고기관(전문기관, sorgnNm)을 org로 넣어 정규화 단계에서 발주처 그룹으로 재분류한다.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Mapping

from ...config import SourceConfig
from ...models import Notice
from ..base import SourceAdapter, SourceError
from ...normalize import norm
from ..common import parse_date, title_is_revision
from ..http import HttpClient
from ..registry import register

BASE = "https://www.iris.go.kr"
LIST_URL = BASE + "/contents/retrieveBsnsAncmBtinSituList.do"
VIEW_URL = BASE + "/contents/retrieveBsnsAncmView.do?ancmId={id}&ancmPrg={prg}"
TABS = ("ancmPre", "ancmIng")       # 접수예정, 접수중
MAX_PAGES = 20


_SAME = {"다부처": "범부처"}   # IRIS 데이터의 '다부처' = 화면 필터의 '범부처'


def _canon(name: str) -> str:
    n = norm(name).replace("자원", "")       # 산업통상자원부 = 산업통상부 (부처 명칭 변경 전후)
    return _SAME.get(n, n)


def _ministry_ok(ministry: str, wanted: list[str]) -> bool:
    m = _canon(ministry)
    return bool(m) and any(_canon(w) == m for w in wanted)


@register("custom:iris")
class IrisAdapter(SourceAdapter):
    def __init__(self, cfg: SourceConfig, secrets: Mapping[str, str] | None = None,
                 http: HttpClient | None = None) -> None:
        super().__init__(cfg, secrets)
        self.http = http or HttpClient()

    def fetch(self, since: date, until: date) -> list[Notice]:
        self.http.get(self.cfg.url)                      # 세션 쿠키 받기
        found: dict[str, Notice] = {}
        wanted = [norm(m) for m in self.cfg.options.get("ministries") or [] if norm(m)]
        for tab in TABS:
            page, total_pages = 1, 1
            while page <= min(total_pages, MAX_PAGES):
                resp = self.http.post(LIST_URL, {"pageIndex": page, "prgmId": "", "ancmPrg": tab},
                                      headers={"X-Requested-With": "XMLHttpRequest"})
                try:
                    data = json.loads(resp.text)
                except ValueError:
                    raise SourceError("IRIS 응답을 해석할 수 없습니다(화면 구조 변경 가능성)") from None
                total_pages = int((data.get("paginationInfo") or {}).get("totalPageCount") or 1)
                for item in data.get("listBsnsAncmBtinSitu") or []:
                    notice = self.to_notice(item, tab)
                    if notice and wanted and not _ministry_ok(notice.ministry, wanted):
                        continue
                    if notice and (not notice.posted_at or notice.posted_at <= until):
                        found.setdefault(notice.uid, notice)
                page += 1
        return list(found.values())

    def to_notice(self, item: dict[str, Any], tab: str) -> Notice | None:
        aid, title = str(item.get("ancmId") or ""), str(item.get("ancmTl") or "").strip()
        if not aid or not title:
            return None
        return Notice(
            uid=f"iris:{aid}",
            source=self.cfg.id,
            source_name=self.cfg.name,
            title=title,
            url=VIEW_URL.format(id=aid, prg=tab),
            agency_group=self.cfg.group,
            ministry=str(item.get("blngGovdSeNm") or ""),
            notice_type=self.cfg.notice_type,
            is_revision=title_is_revision(title),
            org=str(item.get("sorgnNm") or "").strip(),
            contract_info=str(item.get("pbofrTpSeNmLst") or ""),
            posted_at=parse_date(item.get("ancmDe")),
            deadline=parse_date(item.get("rcveEndDe")),
        )

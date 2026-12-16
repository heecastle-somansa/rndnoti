"""매칭: 중복·정정 처리, 제외어, 분류 매칭, 구독자별 선택 (개발요청서 F3~F7, F9, F14, F15).

흐름
  1) 모든 출처 공고 → dedupe_same_uid (F4: 같은 공고의 여러 차수 중 최신만)
  2) drop_expired (마감일이 지난 공고 제외)
  3) dedupe_cross_source (F14: 기관 게시판 > 통합포털)
  4) 구독자마다 select_for_subscriber → 신규/정정 + 마감 임박 리마인드
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from .config import KeywordConfig
from .models import Notice
from .normalize import norm, title_key
from .state import SeenEntry

KIND_NEW = "new"            # 이번 주 처음 보내는 공고
KIND_REVISION = "revision"  # 이미 보낸 공고의 정정·재공고 → '정정' 배지
KIND_ONGOING = "ongoing"    # 지난주까지 이미 보낸 공고 중 아직 마감 전 → 카드 아래 한 줄 목록
KIND_REMINDER = KIND_ONGOING  # (이전 이름)
ONGOING_NO_DEADLINE_DAYS = 28  # 마감일이 없는 공고는 처음 보낸 뒤 4주 동안만 '진행 중'으로 다시 보여준다

REMIND_DAYS = 7             # F9: D-0 ~ D-7


@dataclass
class Subscriber:
    name: str
    email: str
    categories: list[str]
    active: bool = True
    sources: list[str] = field(default_factory=list)          # 비어 있으면 전체
    exclude_sources: list[str] = field(default_factory=list)
    regions: list[str] = field(default_factory=list)      # 지역 공고는 이 지역만 (비면 전체)
    tracks: list[str] = field(default_factory=list)           # 받을 공고 카테고리 (비어 있으면 전체)
    programs: list[str] = field(default_factory=list)         # 부처별 메일에서 받을 사업 분류 (비면 메일 기본값)

    def wants_track(self, track: str) -> bool:
        return not self.tracks or not track or track in self.tracks

    def wants_source(self, source_id: str) -> bool:
        if self.sources and source_id not in self.sources:
            return False
        return source_id not in self.exclude_sources


@dataclass
class Item:
    """메일에 들어갈 공고 한 건 (구독자별 매칭 결과 포함)."""
    notice: Notice
    kind: str = KIND_NEW


# ---------- 1~3) 전체 공고 정리 ----------

def dedupe_same_uid(notices: list[Notice]) -> list[Notice]:
    """같은 uid가 여러 번 나오면 차수가 가장 높은(같으면 나중에 게시된) 것만 남긴다."""
    best: dict[str, Notice] = {}
    for n in notices:
        cur = best.get(n.uid)
        if cur is None or (n.revision_no, n.posted_at or date.min) > (cur.revision_no, cur.posted_at or date.min):
            best[n.uid] = n
    return list(best.values())


def drop_expired(notices: list[Notice], today: date) -> list[Notice]:
    return [n for n in notices if n.deadline is None or n.deadline >= today]


_LEADING_TAG = re.compile(r"^\s*(?:(?:\[[^\]]*\]|\([^)]*\)|【[^】]*】)\s*)+")
# 제목 끝의 날짜·마감 안내 괄호: "(~'27. 1. 4.(월) 14시까지)", "('26.12.15. 한국프레스센터)"
_TRAILING_DATE = re.compile(r"\s*\((?:[^()]|\([^()]*\))*[\d~](?:[^()]|\([^()]*\))*\)\s*$")
MIN_CROSS_KEY = 20      # 이보다 짧은 공고명("2027 정보보호 R&D 공고")은 기관이 다르면 다른 공고로 본다


def _merge_key(title: str) -> str:
    t = _LEADING_TAG.sub("", title or "")
    while (s := _TRAILING_DATE.sub("", t)) != t:
        t = s
    return title_key(t)


def dedupe_cross_source(notices: list[Notice], portal_sources: set[str],
                        title_only_tracks: frozenset[str] | set[str] = frozenset()) -> list[Notice]:
    """F14: 여러 사이트에 올라온 같은 공고는 하나만 남기고, 나머지 게시판 이름을 also_posted에 적는다.

    - 같은 공고 = 공고명(앞쪽 [말머리]·끝쪽 날짜 괄호·공백·괄호 제거)이 같고 마감일이 맞는 것
      (한쪽에 마감일이 없으면 공고명만으로). 기관(게시판)이 달라도 같은 공고로 본다.
      단, 공고명이 짧으면(MIN_CROSS_KEY 미만) 흔한 제목일 수 있어 같은 기관 안에서만 합친다.
    - 입찰(title_only_tracks)과 부처별 공고는 서로 다른 메일이라 합치지 않는다.
    - 남기는 쪽: 기관 게시판 > 통합포털, 금액 있는 쪽(나라장터), 마감일 있는 쪽.
    """
    ordered = sorted(notices, key=lambda n: (n.source in portal_sources, n.budget_krw is None, n.deadline is None))
    kept: list[Notice] = []
    index: dict[tuple[str, str, str], list[int]] = {}
    for n in ordered:
        family = f"track:{n.track}" if n.track and n.track in title_only_tracks else "notice"
        key = _merge_key(n.title)
        key3 = (key, family, "" if len(key) >= MIN_CROSS_KEY else n.agency_group)
        same = index.setdefault(key3, [])
        hit = next((i for i in same if kept[i].deadline is None or n.deadline is None or kept[i].deadline == n.deadline), None)
        if hit is None:
            same.append(len(kept))
            kept.append(n)
            continue
        name = n.source_name or n.source
        if name != kept[hit].source_name and name not in kept[hit].also_posted:
            kept[hit] = replace(kept[hit], also_posted=[*kept[hit].also_posted, name])
    return kept


# ---------- 4) 키워드 매칭 ----------

_ASCII_WORD = re.compile(r"^[a-z0-9]+$")


def _hit(title_norm: str, title_lower: str, word: str) -> bool:
    w = norm(word)
    if not w:
        return False
    if _ASCII_WORD.match(w):
        # 영문·숫자 키워드는 단어 단위로만 찾는다: EDR이 'AutomatED Rotary'·'BEDRock'에 걸리지 않게.
        # 한글과 붙어 있는 경우(APT시스템, 가상PC(VDI))는 그대로 매칭된다
        return re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", title_lower) is not None
    return w in title_norm


def contains_any(title_norm: str, words: tuple[str, ...], title_lower: str | None = None) -> list[str]:
    lower = title_lower if title_lower is not None else title_norm
    return [w for w in words if _hit(title_norm, lower, w)]


# 기업마당 등 지역 공고의 제목 앞 [지역] 표기
REGIONS = ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원",
           "충북", "충남", "전북", "전남", "경북", "경남", "제주")
_REGION_TAG = re.compile(r"^\s*[\[(【]\s*([^\]\)】]+?)\s*[\])】]")


def region_of(title: str) -> str | None:
    """제목 앞 [지역] 태그가 있으면 그 지역 이름, 없으면 None (전국 공고)."""
    m = _REGION_TAG.match(title or "")
    if m and any(m.group(1).startswith(r) for r in REGIONS):
        return m.group(1)
    return None


def region_ok(title: str, regions: list[str]) -> bool:
    if not regions:
        return True
    tag = region_of(title)
    return tag is None or any(r in tag for r in regions)


def match_categories(title: str, chosen: list[str], kw: KeywordConfig,
                     track: str | None = None) -> dict[str, list[str]]:
    """F6·F7: 공통 제외어 → 전체 제외. 분류별 제외어 → 그 분류만 제외. 키워드 하나라도 있으면 매칭.

    분류에 only_in이 있으면 그 공고 카테고리의 공고에만 적용한다(예: '바우처·인프라 지원'은 바우처 공고에만).
    """
    t, low = norm(title), (title or "").lower()
    if contains_any(t, kw.exclude, low):
        return {}
    rule = kw.track_exclude.get(track or "")
    if rule and contains_any(t, rule.words, low) and not contains_any(t, rule.unless, low):
        return {}
    matched: dict[str, list[str]] = {}
    for name in chosen:
        cat = kw.categories.get(name)
        if cat is None or contains_any(t, cat.exclude, low):
            continue
        if cat.only_in and track is not None and track not in cat.only_in:
            continue
        if not cat.regional and region_of(title):
            continue
        if cat.require and not contains_any(t, cat.require, low):
            continue
        hits = contains_any(t, cat.keywords, low)
        if hits:
            matched[name] = hits
    return matched


def classify_against_seen(n: Notice, seen: dict[str, SeenEntry]) -> str | None:
    """F3·F4: 처음 보는 공고면 new, 이미 보낸 공고의 새 차수/정정이면 revision, 그대로면 None(제외)."""
    entry = seen.get(n.uid)
    if entry is None:
        return KIND_NEW
    old = entry.notice
    if n.revision_no > old.revision_no or (n.is_revision and not old.is_revision):
        return KIND_REVISION
    return None


def classify_program(title: str, kw: KeywordConfig) -> str:
    """사업 분류: programs를 위에서부터 보고 처음 맞는 분류. 없으면 program_fallback(기타)."""
    t, low = norm(title), (title or "").lower()
    for p in kw.programs:
        if contains_any(t, p.words, low):
            return p.name
    return kw.program_fallback


def is_excluded(title: str, kw: KeywordConfig, track: str | None) -> bool:
    """공통 제외어·공고 카테고리 전용 제외어에 걸리는지."""
    t, low = norm(title), (title or "").lower()
    if contains_any(t, kw.exclude, low):
        return True
    rule = kw.track_exclude.get(track or "")
    return bool(rule and contains_any(t, rule.words, low) and not contains_any(t, rule.unless, low))


def _pick(n: Notice, sub: Subscriber, kw: KeywordConfig, rules: "PickRules | None") -> Notice | None:
    """구독자에게 보낼 공고면 매칭 정보(키워드·사업 분류)를 채워 돌려준다. 아니면 None."""
    if not sub.wants_source(n.source) or not sub.wants_track(n.track) or not region_ok(n.title, sub.regions):
        return None
    matched = match_categories(n.title, sub.categories, kw, n.track)
    mail = rules.mail_of(n.track) if rules else None
    if mail is None or not mail.programs:
        # 입찰 메일: 키워드만으로 고른다 (사업 분류 없음)
        return replace(n, matched=matched) if matched else None
    # 부처별 메일: 사업 분류가 구독 대상이어야 하고, 키워드가 맞거나 '키워드 없이도 보여 줄 기관'이면 포함
    program = classify_program(n.title, kw)
    if program not in (sub.programs or mail.programs) or is_excluded(n.title, kw, n.track):
        return None
    if matched or (not rules.keyword_required(n.agency_group) and region_of(n.title) is None):
        return replace(n, matched=matched, program=program)
    return None


@dataclass(frozen=True)
class PickRules:
    """부처별 메일처럼 사업 분류로 고르는 메일의 규칙 (groups.yaml의 mails·groups에서 만든다)."""
    mails: tuple = ()
    free_groups: frozenset = frozenset()      # keyword_required: false인 발주처 그룹

    @classmethod
    def from_groups(cls, groups) -> "PickRules":
        return cls(tuple(groups.mails), frozenset(g.name for g in groups.groups if not g.keyword_required))

    def mail_of(self, track: str):
        return next((m for m in self.mails if track in m.tracks), None)

    def keyword_required(self, group: str) -> bool:
        return group not in self.free_groups


def select_for_subscriber(
    pool: list[Notice], seen: dict[str, SeenEntry], sub: Subscriber, kw: KeywordConfig, today: date,
    since: date | None = None, rules: PickRules | None = None,
) -> list[Item]:
    """since를 주면, 처음 보내는 공고라도 since 이전에 게시된 것은 '진행 중' 목록으로 보낸다
    (아직 모집 중인 지난 공고를 함께 모아 오는 부처별 공고용)."""
    items: list[Item] = []
    taken: set[str] = set()
    for n in pool:
        kind = classify_against_seen(n, seen)
        if kind is None:
            continue
        picked = _pick(n, sub, kw, rules)
        if picked is None:
            continue
        if kind == KIND_NEW and since and n.posted_at and n.posted_at < since:
            kind = KIND_ONGOING
        items.append(Item(picked, kind))
        taken.add(n.uid)
    # 이미 보낸 공고 중 아직 마감 전(모집·게시 중)인 공고는 매주 '진행 중' 목록으로 다시 포함
    for uid, entry in seen.items():
        if uid in taken or not still_open(entry, today):
            continue
        picked = _pick(entry.notice, sub, kw, rules)
        if picked is not None:
            items.append(Item(picked, KIND_ONGOING))
    return items


def still_open(entry: SeenEntry, today: date) -> bool:
    n = entry.notice
    if n.deadline is not None:
        return n.deadline >= today
    return entry.first_sent >= today - timedelta(days=ONGOING_NO_DEADLINE_DAYS)


def update_seen(seen: dict[str, SeenEntry], sent: list[Item], today: date) -> dict[str, SeenEntry]:
    """발송한 신규·정정 공고를 seen에 기록한다. 정정은 처음 보낸 날을 유지하고 내용만 갱신."""
    out = dict(seen)
    for item in sent:
        if item.kind == KIND_ONGOING:
            continue
        n = replace(item.notice, matched={})
        prev = out.get(n.uid)
        out[n.uid] = SeenEntry(first_sent=prev.first_sent if prev else today, notice=n)
    return out

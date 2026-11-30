"""2026-11-30 요청: 부처별 메일의 사업 분류·키워드 분리, 부처 순서, 모집 중 공고 수집."""
from datetime import date

from rnd_noti.config import load_config
from rnd_noti.match import KIND_NEW, KIND_ONGOING, PickRules, Subscriber, classify_program, select_for_subscriber
from rnd_noti.models import Notice
from rnd_noti.normalize import assign_group
from rnd_noti.report import build_report, render
from rnd_noti.subscribers import load_subscribers

CFG = load_config()
KW, G = CFG.keywords, CFG.groups
RULES = PickRules.from_groups(G)
TODAY, SINCE = date(2026, 11, 30), date(2026, 11, 24)
ME = Subscriber("본인", "me@x.example", categories=[c for c, v in KW.categories.items() if v.in_all])


def N(uid, title, group, track="R&D", posted=date(2026, 11, 27), deadline=date(2026, 12, 20), source="iris"):
    return Notice(uid=uid, source=source, title=title, agency_group=group, track=track,
                  posted_at=posted, deadline=deadline)


def test_program_classification():
    assert classify_program("2026년 지역거점 AX 혁신 기술개발 사업 신규지원 대상과제 재공고", KW) == "R&D 과제"
    assert classify_program("2027년도 소부장 특화단지 R&D 기술수요조사 공고", KW) == "수요조사"
    assert classify_program("2026년도 국제공동연구 신속지원사업 선정결과 공고", KW) == "결과 발표"
    assert classify_program("2026 ACDC(AI Cyber Defense Contest) 참관객 모집", KW) == "교육·행사"
    assert classify_program("정보보호 인증제품 조달청 벤처나라 추천 희망기업 모집 공고", KW) == "판로·해외진출"
    assert classify_program("TIPA ValueUP 프로그램 20기 참여기업 모집 공고", KW) == "기업 지원사업"
    assert classify_program("공고 테스트", KW) == "기타"


def pick(*notices, since=SINCE):
    return {i.notice.uid: i for i in select_for_subscriber(list(notices), {}, ME, KW, TODAY, since=since, rules=RULES)}


def test_major_agency_shown_without_keyword_but_other_agency_needs_keyword():
    got = pick(N("a", "2027년 미래모빌리티 신규과제 공모", "KEIT"),
               N("b", "2027년 정밀농업 R&D 신규과제 공모", "기타 기관"),
               N("c", "2027년 망분리 고도화 R&D 신규과제 공모", "기타 기관"))
    assert set(got) == {"a", "c"}
    assert got["a"].notice.program == "R&D 과제" and got["a"].notice.matched == {}
    assert "망분리·VDI" in got["c"].notice.matched


def test_excluded_programs_and_regional_without_keyword():
    got = pick(N("a", "화이트햇스쿨 제5기 신규멘토 모집", "KISA"),
               N("b", "2026년도 국제공동연구 선정결과 공고", "IRIS 통합공고"),
               N("c", "[경남] 2027년 지역디지털 사업화지원사업 모집 공고", "중소벤처기업부"))
    assert got == {}


def test_still_open_old_posts_go_to_ongoing_list():
    got = pick(N("old", "2027년도 1차 개인기초연구 신규과제 공모", "IRIS 통합공고", posted=date(2026, 10, 30)),
               N("new", "2027년 AI 반도체 R&D 신규과제 공모", "IITP"))
    assert got["old"].kind == KIND_ONGOING and got["new"].kind == KIND_NEW


def test_bid_mail_unchanged_keyword_only():
    got = pick(N("a", "업무망 VDI 시스템 구축", "나라장터", track="입찰"),
               N("b", "청사 신축 기본설계 용역", "나라장터", track="입찰"))
    assert set(got) == {"a"} and got["a"].notice.program == ""


def test_iris_notice_grouped_by_ministry_when_no_alias():
    assert assign_group("한국연구재단", G, "과학기술정보통신부") == "IRIS 통합공고"
    assert assign_group("정보통신기획평가원", G, "과학기술정보통신부") == "IITP"
    assert assign_group("한국에너지기술평가원", G, "기후에너지환경부") == "기타 기관"


def test_ministry_bands_and_order_in_mail():
    items = list(pick(N("k", "2027 디스플레이 R&D 신규과제", "KEIT"),
                      N("s", "중소기업 기술개발 R&D 공고", "중소벤처기업부"),
                      N("n", "AX 실증 지원사업 참여기업 모집", "NIPA"),
                      N("i", "2027 정보보호 R&D 신규과제", "IITP"),
                      N("x", "정보보호 해외진출 지원사업 모집", "기타 기관")).values())
    mail = G.mails[1]
    r = build_report(items, ME.categories, G, TODAY, SINCE, TODAY, [], mail=mail)
    bands = [s.track_label for s in r.sections if s.first_in_track]
    assert bands == ["과학기술정보통신부", "산업통상부", "중소벤처기업부", "기타 기관"]
    assert [s.name for s in r.sections] == ["IITP", "NIPA", "KEIT", "중소벤처기업부", "기타 기관"]
    html, text = render(r)
    assert "분류: <b>R&amp;D 과제</b>" in html and "분류: R&D 과제" in text


def test_subscriber_all_keyword_categories():
    raw = '[{"name":"본인","email":"me@x.example","categories":["전체"]},' \
          '{"name":"지인","email":"f@x.example","categories":["생체인증·출입보안"]}]'
    subs, warnings = load_subscribers(raw, KW, {s.id for s in CFG.sources}, G)
    me, friend = subs
    assert "개인정보" in me.categories and "EDR" in me.categories and "생체인증·출입보안" not in me.categories
    assert "AX" not in KW.categories and "생성형 AI" not in KW.categories      # 2026-11-30 삭제
    assert friend.categories == ["생체인증·출입보안"] and not warnings

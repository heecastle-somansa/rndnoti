"""12단계 테스트: 상세 본문에서 마감일 찾기(KISIA·중기부·NIA), 접수 시작일 기준 게시일(smtech), 과기정통부 목록 변경.

본문 문구는 2026-12-07 실제 화면에서 옮겼다. 운영 설정(config/)의 출처 설정을 그대로 쓴다.
"""
from datetime import date

from rnd_noti.config import load_config
from rnd_noti.sources.custom.msit import parse_list
from rnd_noti.sources.generic_board import deadline_in_text
from rnd_noti.sources.registry import get_adapter_class
from tests.fakes import fake_http, fixture_text

LIVE = {s.id: s for s in load_config().sources}


def test_deadline_in_text_real_phrases():
    kisia = "본 공고 기간: 2026. 11. 23.(월)  ~ 2026. 12. 4.(금) 15:00\nㅇ 사업기간: 계약체결일 ~ 2027년 12월 31일"
    assert deadline_in_text(kisia) == date(2026, 12, 4)
    # 중기부: 위쪽 표의 빈 '신청기간 ~' 칸은 건너뛰고, 끝 날짜의 연·월 생략('~ 23일')을 채운다
    mss = "신청기간\n~\n□ 신청기간\n◦ (공고기간) 2026년 12월 2일(수) ~ 23일(수)"
    assert deadline_in_text(mss) == date(2026, 12, 23)
    nia = "가. 접수 기간 :\n2026. 12. 7.(월) 〜 12. 11.(금), 18:00까지"        # 날짜가 다음 줄, 물결표 '〜'
    assert deadline_in_text(nia) == date(2026, 12, 11)
    assert deadline_in_text("조사기간 : ~2026.11.18(수)까지") == date(2026, 11, 18)
    assert deadline_in_text("접수기간: 2026.12.20 ~ 01.10") == date(2027, 1, 10)
    # 본문 오타(2062년)는 게시일 기준으로 걸러 내고 다음 줄에서 찾는다
    typo = "공모기간 : 2062.11.12.(목)~11.30.(월) 마감일\n1. 접수마감(2026.11.30.(월) 18:00) 까지"
    assert deadline_in_text(typo, date(2026, 11, 17)) == date(2026, 11, 30)
    assert deadline_in_text("사업기간: 2026.1.1 ~ 2026.12.31") is None


def test_kisia_reads_deadline_from_detail():
    listing = ('<table><tr><td class="kb-td-title"><a href="kboard_view.php?PN=68&no=1840&page=1">'
               '[본공고] 2027년도 정보보호산업진흥포털 홈페이지 개발 및 운영지원 용역 모집</a></td>'
               '<td class="kb-date">2026-11-23</td></tr></table>')
    detail = "<div><p>본 공고 기간: 2026. 11. 23.(월) ~ <span>2026. 12. 4.(금) 15:00</span></p></div>"
    http, session = fake_http(lambda m, u, kw: detail if "kboard_view" in u else listing)
    got = get_adapter_class("generic_board")(LIVE["kisia"], {}, http=http).fetch(date(2026, 11, 20), date(2026, 12, 7))
    assert [(n.uid, n.deadline) for n in got] == [("kisia:1840", date(2026, 12, 4))]


def test_mss_detail_with_escaped_html_body():
    detail = ('<dl><dt>신청기간</dt><dd>~</dd></dl><textarea>&lt;div&gt;□ 신청기간&lt;br /&gt;\n'
              '◦ (신청&amp;middot;접수기간) 2026년 12월 2일(수) ~ 23일(수) 16:00까지&lt;br /&gt;</textarea>')
    adapter = get_adapter_class("generic_board")(LIVE["mss"], {}, http=fake_http(lambda m, u, kw: detail)[0])
    assert adapter._detail_deadline("https://www.mss.go.kr/x", date(2026, 12, 2)) == date(2026, 12, 23)


def test_smtech_monthly_notice_uses_open_date():
    """미리 등록(10-01)해 두고 12-01에 접수를 여는 연구인력 파견 공고 → 접수가 열린 뒤에는 12-01을 게시일로."""
    adapter = get_adapter_class("generic_board")(LIVE["smtech"], {}, http=fake_http(lambda m, u, kw: "")[0])
    html = fixture_text("board_smtech.html")
    first = adapter.parse_rows(html, date(2026, 12, 7))[0]       # 11월 공고: 등록 10-01, 접수 11-01~11-30
    assert (first.uid, first.posted_at) == ("smtech:S02847-11", date(2026, 11, 1))
    assert adapter.parse_rows(html, date(2026, 10, 20))[0].posted_at == date(2026, 10, 1)   # 아직 접수 전


def test_msit_new_markup():
    html = """
    <a href="/bbs/view.do?nttSeqNo=3186919" onclick="fn_detail(3186919); return false;" title="상세보기">
        <div class="num" aria-label="번호" id="td_NO_0" ></div>
        <p class="title" id="td_NTT_SJ_0">2027년 사이버보안 데이터 확보·공급 지원사업」 수행기관 모집 공고</p>
    </a>
    <script>
    sHtml+= unescape('2027년 사이버보안 데이터 확보·공급 지원사업」 수행기관 모집 공고');
    $('#td_'+'NTT_SJ'+'_0').html(sHtml);
    //$('#td_'+'REG_DT'+'_0').html('2026-12-04');
    $('#td_'+'REG_DT'+'_0').html('Dec 4, 2026');
    </script>"""
    assert parse_list(html) == [("3186919", "2027년 사이버보안 데이터 확보·공급 지원사업」 수행기관 모집 공고", date(2026, 12, 4))]


def test_kisa_notice_board():
    """KISA 공지사항(www.kisa.or.kr/401): 사업 공고·설명회·성과공유회만 부처별 메일 분류에 들고, 마감일은 제목에서."""
    from rnd_noti.match import classify_program
    listing = """<table class="tbl_board notice"><tbody>
    <tr class="notice"><td class="num"><span class="cate">공지</span></td><td class="sbj txtL">
      <a href="/401/form?postSeq=3814&amp;page=1">2027년 사이버보안 데이터 확보·공급 지원사업 수행기관 모집 공고(~'27. 1. 4.(월) 14시까지)</a></td>
      <td class="date">2026-12-04</td></tr>
    <tr><td class="num">1583</td><td class="sbj txtL"><a href="/401/form?postSeq=3815&amp;page=1">2027년 사이버보안 특화 AI 모델 연계 사업설명회 개최('26.12.15. 한국프레스센터)</a></td>
      <td class="date">2026-12-08</td></tr>
    <tr><td class="num">1582</td><td class="sbj txtL"><a href="/401/form?postSeq=3813&amp;page=1">2026년 양자내성암호 전환 성과공유회 개최(12.9, 시그니엘 서울)</a></td>
      <td class="date">2026-12-01</td></tr>
    <tr><td class="num">1581</td><td class="sbj txtL"><a href="/401/form?postSeq=3812&amp;page=1">불법스팸 방지를 위한 정보통신망법 안내서(제8차 개정본)</a></td>
      <td class="date">2026-11-30</td></tr></tbody></table>"""
    http, _ = fake_http(lambda m, u, kw: "<p>본문</p>" if "form?" in u else listing)
    got = get_adapter_class("generic_board")(LIVE["kisa_notice"], {}, http=http).fetch(date(2026, 11, 30), date(2026, 12, 14))
    kw = load_config().keywords
    assert [(n.uid, n.deadline, classify_program(n.title, kw)) for n in got] == [
        ("kisa_notice:3814", date(2027, 1, 4), "기업 지원사업"),
        ("kisa_notice:3815", date(2026, 12, 15), "사업설명회·성과공유회"),
        ("kisa_notice:3813", None, "사업설명회·성과공유회"),
        ("kisa_notice:3812", None, "기타"),            # 일반 안내 → 메일에 담지 않음
    ]
    rnd_mail = next(m for m in load_config().groups.mails if "사업설명회·성과공유회" in m.programs)
    assert rnd_mail.tracks != ["입찰"]


def test_blocked_site_message():
    import pytest
    from rnd_noti.sources.base import SourceError
    http, _ = fake_http(lambda m, u, kw: "<html><title>&#51217;&#44540; &#51228;&#54620; 안내</title></html>")
    with pytest.raises(SourceError, match="해외 접속"):
        get_adapter_class("generic_board")(LIVE["kisa"], {}, http=http).fetch(date(2026, 12, 1), date(2026, 12, 14))


def test_kisa_contract_goes_through_korea_relay():
    import pytest
    from rnd_noti.sources.base import SourceError
    listing = '<table class="board"><tbody><tr><td class="ellipsis"><a href="/advertise/view?seq=7">위탁과제 공고</a></td><td class="date">26.12.10 ~ 26.12.24 14:00</td></tr></tbody></table>'
    cls = get_adapter_class("generic_board")
    with pytest.raises(SourceError, match="한국 중계 서버"):                  # 중계 서버가 없으면 이유를 알려 줌
        cls(LIVE["kisa"], {}, http=fake_http(lambda m, u, kw: listing)[0]).fetch(date(2026, 12, 1), date(2026, 12, 14))
    http, _ = fake_http(lambda m, u, kw: listing)
    got = cls(LIVE["kisa"], {"KR_PROXY": "socks5h://127.0.0.1:1080"}, http=http).fetch(date(2026, 12, 1), date(2026, 12, 14))
    assert http.session.proxies["https"] == "socks5h://127.0.0.1:1080"
    assert [(n.uid, n.deadline) for n in got] == [("kisa:7", date(2026, 12, 24))]

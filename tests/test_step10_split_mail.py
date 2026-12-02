"""2026-11-30 요청: 메일 2통 분리, 진행 중 공고 계속 표시, 입찰 유지관리·운영 용역 제외, 월요일 08:00 발송."""
from dataclasses import replace
from datetime import date

from rnd_noti.config import Category, KeywordConfig, MailKind, TrackExclude, load_config
from rnd_noti.match import match_categories
import pytest

from tests.test_step7_run import CFG, ENV, FakeSMTP, body, run, sent_messages


@pytest.fixture(autouse=True)
def reset_smtp():
    FakeSMTP.instances = []

MAILS = (MailKind("입찰", "나라장터·기관 입찰 공고", ("입찰",)),
         MailKind("부처별", "부처별 R&D·지원사업 공고", ("R&D", "바우처")))
CFG2 = replace(CFG, groups=replace(CFG.groups, mails=MAILS))


def test_two_mails_per_subscriber_split_by_category(tmp_path):
    assert run(tmp_path, cfg=CFG2) == 0
    me = [m for m in sent_messages() if m["To"] == "me@corp.example"]
    subjects = [m["Subject"] for m in me]
    assert any(s.startswith("[R&D Noti] 입찰 ") for s in subjects)
    assert any(s.startswith("[R&D Noti] 부처별 ") for s in subjects)
    bid = body(next(m for m in me if "입찰 " in m["Subject"]))
    rnd = body(next(m for m in me if "부처별 " in m["Subject"]))
    assert "논리적 망분리" in bid and "논리적 망분리" not in rnd
    assert "제로트러스트" in rnd and "제로트러스트" not in bid


def test_mail_with_nothing_is_not_sent(tmp_path):
    assert run(tmp_path, cfg=CFG2) == 0
    friend = [m["Subject"] for m in sent_messages() if m["To"] == "friend@suprema.example"]
    assert len(friend) == 1 and friend[0].startswith("[R&D Noti] 입찰 ")   # 지인은 입찰 공고만 있음


def test_ongoing_notices_listed_every_week_until_deadline(tmp_path):
    run(tmp_path, cfg=CFG2)
    FakeSMTP.instances = []
    run(tmp_path, cfg=CFG2, today=date(2026, 11, 16))            # 다음 주: 마감 11-20 공고는 아직 진행 중
    bid = body(next(m for m in sent_messages() if m["To"] == "me@corp.example" and "입찰 " in m["Subject"]))
    cards, ongoing = bid.split("진행 중 (지난주 이전 게시, 아직 마감 전)", 1)
    assert "논리적 망분리" in ongoing and "논리적 망분리" not in cards
    FakeSMTP.instances = []
    run(tmp_path, cfg=CFG2, today=date(2026, 11, 23))            # 마감 지남 → 더 이상 안 나옴
    assert not any("논리적 망분리" in body(m) for m in sent_messages())


KW = KeywordConfig(exclude=(), categories={"보안": Category("보안", ("정보보호", "가상화", "클라우드", "정보보안"))},
                   track_exclude={"입찰": TrackExclude(
                       words=("유지관리", "유지보수", "위탁운영", "운영지원", "운영인력"),
                       unless=("구축", "교체", "구매", "고도화", "업그레이드"))})


def test_bid_maintenance_and_operation_excluded():
    for t in ["2026년도 정보보호시스템 등 통합 유지보수",
              "대구센터 클라우드 인프라 운영·유지관리(2027년~2028년) 사업",
              "숭의여자대학교 전산 정보보안 운영 인력 용역"]:
        assert match_categories(t, ["보안"], KW, "입찰") == {}, t
    assert match_categories("서버 가상화 솔루션 업그레이드", ["보안"], KW, "입찰")
    assert match_categories("정보보호시스템 교체 및 유지보수", ["보안"], KW, "입찰")   # 교체가 함께 있으면 유지
    assert match_categories("정보보호 유지관리 지원사업", ["보안"], KW, "바우처")       # 입찰 외 카테고리는 영향 없음


def test_schedule_skip_when_already_sent_today(tmp_path):
    assert run(tmp_path, cfg=CFG2) == 0
    FakeSMTP.instances = []
    assert run(tmp_path, cfg=CFG2, env={**ENV, "RUN_TRIGGER": "schedule"}) == 0
    assert sent_messages() == []                                 # 같은 날 두 번째 예약 실행은 건너뜀


def test_live_config_has_two_mails_and_bid_exclusion():
    cfg = load_config()
    assert [m.name for m in cfg.groups.mails] == ["입찰", "부처별"]
    assert "유지관리" in cfg.keywords.track_exclude["입찰"].words


def test_test_mode_sends_only_to_admin_and_keeps_state(tmp_path):
    import json as _json
    from rnd_noti.main import run_weekly
    from tests.test_step7_run import adapters, mailer
    state = tmp_path / "state"
    state.mkdir()
    assert run_weekly(CFG2, ENV, date(2026, 11, 9), tmp_path / "out", state, dry_run=False, test=True,
                      adapter_factory=adapters(), mailer_factory=mailer()) == 0
    msgs = sent_messages()
    assert msgs and {m["To"] for m in msgs} == {"admin@corp.example"}
    assert all(m["Subject"].startswith("[테스트 · ") for m in msgs)
    assert any("본인 메일" in m["Subject"] for m in msgs) and any("지인 메일" in m["Subject"] for m in msgs)
    assert not (state / "last_run.json").exists() and not (state / "seen.json").exists()



def test_subject_omits_prespec_when_zero():
    from rnd_noti.match import KIND_NEW, Item
    from rnd_noti.models import NOTICE_TYPE_PRE, Notice
    from rnd_noti.report import build_report
    main = Item(Notice(uid="a", source="g2b_bid", title="VDI 구축", track="입찰", agency_group="나라장터",
                       posted_at=date(2026, 11, 30), matched={"망분리·VDI": ["VDI"]}), KIND_NEW)
    pre = Item(Notice(uid="b", source="g2b_prespec", title="망연계 교체", track="입찰", agency_group="나라장터",
                      notice_type=NOTICE_TYPE_PRE, posted_at=date(2026, 11, 30), matched={"망분리·VDI": ["망연계"]}), KIND_NEW)
    today = date(2026, 11, 30)
    r = build_report([main], ["망분리·VDI"], CFG2.groups, today, today, today, [], mail=MAILS[0])
    assert r.subject.endswith("— 신규 공고 1건") and r.heading.endswith("이번 주 신규 공고 1건")
    r = build_report([main, pre], ["망분리·VDI"], CFG2.groups, today, today, today, [], mail=MAILS[0])
    assert r.subject.endswith("— 신규 공고 1건, 사전규격/수요조사 1건")

def test_manual_send_goes_to_subscribers_and_keeps_schedule_window(tmp_path):
    import json as _json
    from rnd_noti.main import run_weekly
    from tests.test_step7_run import adapters, mailer
    state = tmp_path / "state"
    state.mkdir()
    (state / "last_run.json").write_text(_json.dumps({"last_success_date": "2026-11-02"}), encoding="utf-8")
    assert run_weekly(CFG2, {**ENV, "RUN_TRIGGER": "workflow_dispatch"}, date(2026, 11, 9), tmp_path / "out", state,
                      dry_run=False, manual_send=True, adapter_factory=adapters(), mailer_factory=mailer()) == 0
    to = {m["To"] for m in sent_messages()}
    assert "me@corp.example" in to and "admin@corp.example" not in to       # 구독자에게 실제 발송
    assert not any(m["Subject"].startswith("[테스트") for m in sent_messages())
    assert _json.loads((state / "last_run.json").read_text(encoding="utf-8"))["last_success_date"] == "2026-11-02"
    assert (state / "seen.json").exists()                                    # 보낸 공고는 기록


def test_test_mode_only_admins_own_mail(tmp_path):
    import json as _json
    from rnd_noti.main import run_weekly
    from tests.test_step7_run import SUBS, adapters, mailer
    state = tmp_path / "state"
    state.mkdir()
    env = dict(ENV, ADMIN_EMAIL="Me@corp.example")   # 운영자 = 구독자 '본인'
    assert run_weekly(CFG2, env, date(2026, 11, 9), tmp_path / "out", state, dry_run=False, test=True,
                      adapter_factory=adapters(), mailer_factory=mailer()) == 0
    msgs = sent_messages()
    assert msgs and {m["To"] for m in msgs} == {"Me@corp.example"}
    assert all("본인 메일" in m["Subject"] for m in msgs)               # 지인 메일은 만들지 않음

"""실행 진입점: 수집 → 정규화 → 매칭 → 리포트 → 발송 (개발요청서 2장).

    python -m rnd_noti.main --mode normal          정상: 메일 발송 + 상태 갱신
    python -m rnd_noti.main --mode dry-run         미리보기: HTML 파일만 저장, 발송·상태 갱신 없음
    python -m rnd_noti.main --mode check_sources   출처 점검: 출처별 수집 결과만 운영자에게
    python -m rnd_noti.main --mode send            수시 발송: 최근 7일 공고로 구독자 전원에게 지금 1번 발송 (예약 일정과 무관)
    python -m rnd_noti.main --mode test            테스트 메일: 최근 7일 공고로 운영자 본인 메일만 만들어 운영자에게 발송 (상태 갱신 없음)
    python -m rnd_noti.main --mode validate        설정 검사: config/*.yaml 형식만 확인 (접속·발송 없음)

비밀값은 환경변수(GitHub Secrets)에서 읽는다. 로그에는 구독자 name만 쓴다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import replace, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Mapping

from . import state as st
from .config import AppConfig, ConfigError, SourceConfig, load_config
from .mailer import MailError, Mailer, MailSettings, build_message, describe_bad_value, find_addresses
from .match import (ONGOING_NO_DEADLINE_DAYS, Item, PickRules, Subscriber, dedupe_cross_source, dedupe_same_uid, drop_expired,
                    select_for_subscriber, update_seen)
from .models import Notice
from .normalize import assign_group, normalize, passes_title_filter
from .report import build_report, render, render_named
from .sources.base import SourceError
from .sources.http import mask
from .sources.registry import create_adapter
from .subscribers import SubscriberError, load_subscribers

ROOT = Path(__file__).resolve().parents[2]
CHECK_DAYS = 30            # 출처 점검 모드의 조회 기간 (게시판)
API_CHECK_DAYS = 7         # 출처 점검 모드의 조회 기간 (나라장터 API: 건수가 많아 하루 호출 한도를 아끼려고 짧게)
SECRET_KEYS = ("DATA_GO_KR_KEY", "SMTP_PASSWORD", "SMTP_USER", "ADMIN_EMAIL", "MAIL_REPLY_TO")


@dataclass
class SourceResult:
    source: SourceConfig
    status: str                      # 성공 | 실패 | 꺼짐
    notices: list[Notice] = field(default_factory=list)
    error: str = ""
    warnings: list[str] = field(default_factory=list)   # 성공했지만 확인이 필요한 점 (예: 주소 이동)
    since: date | None = None                            # 이 출처에 실제로 적용한 수집 시작일
    calls: int = 0                                       # 이 출처에 보낸 요청 수


def log(msg: str = "") -> None:
    print(msg, flush=True)


def _secrets(env: Mapping[str, str]) -> list[str]:
    values = [env.get(k, "") for k in SECRET_KEYS]
    values += find_addresses(env.get("ADMIN_EMAIL", "")) + find_addresses(env.get("SMTP_USER", ""))
    try:
        values += [s.get("email", "") for s in json.loads(env.get("SUBSCRIBERS_JSON") or "[]")]
    except (ValueError, AttributeError):
        pass
    return [v for v in values if v]


def mask_in_actions(env: Mapping[str, str]) -> None:
    """GitHub Actions 로그에서 구독자 주소 등이 혹시라도 보이지 않게 가린다(이중 안전장치)."""
    if env.get("GITHUB_ACTIONS") == "true":
        for value in _secrets(env):
            print(f"::add-mask::{value}", flush=True)


# ---------- 수집 ----------

def collect(cfg: AppConfig, env: Mapping[str, str], since: date, until: date,
            include_disabled: bool = False, adapter_factory: Callable = create_adapter,
            health: Mapping[str, st.SourceHealth] | None = None,
            since_for: Callable[[SourceConfig], date] | None = None) -> list[SourceResult]:
    results = []
    health = health or {}
    secrets = _secrets(env)
    for src in cfg.sources:
        if not src.enabled:
            if include_disabled:
                results.append(SourceResult(src, "꺼짐", error=src.note))
            continue
        # 지난번에 실패했던 출처는 그때 못 모은 기간부터 다시 모은다(이미 보낸 공고는 seen이 걸러 줌)
        src_since = since_for(src) if since_for else st.catch_up_since(since, until, health.get(src.id))
        adapter = None
        try:
            adapter = adapter_factory(src, env)
            raw = adapter.fetch(src_since, until)
            notices = [normalize(n, src, cfg.groups) for n in raw if passes_title_filter(n.title, src.title_filter)]
            result = SourceResult(src, "성공", notices)
        except SourceError as exc:
            result = SourceResult(src, "실패", error=mask(str(exc), secrets))
        except Exception as exc:                              # 예상 못 한 오류도 그 출처만 실패 처리
            result = SourceResult(src, "실패", error=mask(f"{type(exc).__name__}: {exc}", secrets)[:300])
        result.since = src_since
        result.calls = int(getattr(getattr(adapter, "http", None), "calls", 0) or 0)
        moved = getattr(getattr(adapter, "http", None), "moved", None) or {}
        result.warnings = [mask(f"주소가 옮겨졌습니다: {old} → {new} (sources.yaml의 url을 새 주소로 바꿔 주세요)", secrets)
                           for old, new in moved.items()]
        results.append(result)
    return results


def source_table(results: list[SourceResult]) -> str:
    lines = ["| 출처 | id | 카테고리 | 결과 | 건수 | 호출 | 비고 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        note = " / ".join([r.error or r.source.note, *r.warnings]).strip(" /").replace("|", "/")
        lines.append(f"| {r.source.name} | {r.source.id} | {r.source.track} | {r.status} | {len(r.notices)} | {r.calls} | {note} |")
    return "\n".join(lines)


def write_summary(env: Mapping[str, str], text: str) -> None:
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n\n")


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name)


# ---------- 운영자 알림 ----------

def send_admin(env: Mapping[str, str], subject: str, html: str, text: str, mailer_factory=Mailer) -> bool:
    raw = (env.get("ADMIN_EMAIL") or "").strip()
    if not raw:
        log("ADMIN_EMAIL이 없어 운영자 알림 메일을 보내지 않았습니다")
        return False
    admins = find_addresses(raw)          # 따옴표·이름이 섞였거나 여러 주소를 적어도 주소만 골라 쓴다
    if not admins:
        log(f"운영자 알림 메일 발송 실패: ADMIN_EMAIL에서 메일 주소를 찾지 못했습니다 ({describe_bad_value(raw)}). "
            "Secrets의 ADMIN_EMAIL에 주소만(예: name@company.com) 다시 넣어 주세요")
        return False
    try:
        settings = MailSettings.from_env(env)
        with mailer_factory(settings) as m:
            for admin in admins:           # 운영자가 여럿이어도 한 통에 한 사람씩
                m.send(build_message(settings, admin, subject, html, text))
        log(f"운영자 알림 메일 발송 완료 ({len(admins)}명)")
        return True
    except MailError as exc:
        log(f"운영자 알림 메일 발송 실패: {exc}")
        return False


def admin_error(env, title: str, lines: list[str], mailer_factory=Mailer, *,
                subject: str = "", footer: str = "") -> None:
    subject = subject or f"[R&D Noti] 오류: {title}"
    html = render_named("admin_error.html", subject=subject, title=title, lines=lines, footer=footer)
    send_admin(env, subject, html, "\n".join([title, *lines]), mailer_factory)


# ---------- 출처 추적 (실패·주소 이동) ----------

def next_health(results: list[SourceResult], prev: Mapping[str, st.SourceHealth]) -> dict[str, st.SourceHealth]:
    """이번 실행 결과로 '실패 중인 출처' 기록을 새로 만든다. 성공한 출처는 기록에서 빠진다."""
    out = {}
    for r in results:
        if r.status != "실패":
            continue
        old = prev.get(r.source.id)
        out[r.source.id] = st.SourceHealth(streak=(old.streak if old else 0) + 1,
                                           since=old.since if old else r.since, error=r.error)
    return out


def source_alert_lines(results: list[SourceResult], health: Mapping[str, st.SourceHealth]) -> list[str]:
    """운영자에게 알릴 출처 문제(실패·주소 이동). 없으면 빈 목록."""
    lines = []
    for r in results:
        h = health.get(r.source.id)
        if r.status == "실패" and h:
            lines.append(f"[실패 {h.streak}회 연속] {r.source.name} ({r.source.id}) — "
                         f"{h.since}부터의 공고를 못 모았습니다. 사유: {r.error}")
        lines += [f"[주소 변경] {r.source.name} ({r.source.id}) — {w}" for w in r.warnings]
    return lines


ALERT_FOOTER = ("구독자 메일은 정상 발송했습니다. 실패한 출처는 복구되면 못 모은 기간(최대 60일)을 자동으로 다시 모읍니다. "
                "고치는 법: config/sources.yaml에서 해당 출처의 url을 새 주소로 바꾸거나, 더 쓰지 않을 출처는 "
                "enabled: false로 끕니다. 주소를 바꿔도 실패하면 화면 구조가 바뀐 것이니 Claude Code에 수정을 요청하세요.")


# ---------- 모드별 실행 ----------

def run_check_sources(cfg: AppConfig, env, today: date, out_dir: Path, *,
                      adapter_factory=create_adapter, mailer_factory=Mailer) -> int:
    since = today - timedelta(days=CHECK_DAYS)
    days_of = lambda s: API_CHECK_DAYS if s.type.startswith("api_") else CHECK_DAYS
    results = collect(cfg, env, since, today, include_disabled=True, adapter_factory=adapter_factory,
                      since_for=lambda s: today - timedelta(days=days_of(s)))
    table = source_table(results)
    log(table)
    write_summary(env, "## 출처 점검 결과\n\n" + table)
    color = {"성공": "#039855", "실패": "#d92d20", "꺼짐": "#667085"}
    rows = [{
        "id": r.source.id, "name": f"[{r.source.track}] {r.source.name}" if r.source.track else r.source.name,
        "status": r.status, "color": color[r.status],
        "count": len(r.notices), "calls": r.calls,
        "reason": " / ".join([r.error, *r.warnings] + (
            [f"최근 {days_of(r.source)}일간 새 글이 없습니다. 게시판이 다른 주소로 옮겨졌는지 확인해 보세요"]
            if r.status == "성공" and not r.notices else [])).strip(" /"),
        "recent": [f"{n.posted_at or ''} {n.title}" for n in
                   sorted(r.notices, key=lambda n: n.posted_at or date.min, reverse=True)[:3]],
    } for r in results]
    count = {s: sum(1 for r in results if r.status == s) for s in color}
    subject = f"[R&D Noti] 출처 점검 — 성공 {count['성공']}, 실패 {count['실패']}, 꺼짐 {count['꺼짐']}"
    html = render_named("check_sources.html", subject=subject, rows=rows, period=f"{since} ~ {today} (나라장터 API는 최근 {API_CHECK_DAYS}일)",
                        ok=count["성공"], failed=count["실패"], off=count["꺼짐"])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "check_sources.html").write_text(html, encoding="utf-8")
    if not send_admin(env, subject, html, table, mailer_factory):
        log("점검 결과 메일을 보내지 못했습니다. 위 표와 Summary 화면에서 결과를 확인하고, 메일 관련 Secrets를 점검하세요")
        return 1
    return 0


def _subscribers(cfg: AppConfig, env, dry_run: bool) -> list[Subscriber]:
    raw = env.get("SUBSCRIBERS_JSON", "")
    if not raw and dry_run:
        log("SUBSCRIBERS_JSON이 없어 '모든 분류를 구독하는 예시 구독자' 1명으로 미리보기를 만듭니다")
        raw = json.dumps([{"name": "미리보기_전체분류", "email": "preview@example.com", "active": True,
                           "categories": list(cfg.keywords.categories)}])
    subs, warnings = load_subscribers(raw, cfg.keywords, {s.id for s in cfg.sources}, cfg.groups)
    for w in warnings:
        log(f"주의: {w}")
    return subs


def log_match_detail(name: str, items: list[Item]) -> None:
    """미리보기 모드에서 키워드 점검용: 어떤 공고가 어떤 키워드로 걸렸는지와 키워드별 건수를 로그에 남긴다."""
    counts: dict[str, int] = {}
    log(f"::group::매칭 상세 — {name} ({len(items)}건)")
    for it in items:
        n = it.notice
        hits = [f"{c}:{w}" for c, ws in n.matched.items() for w in ws]
        for h in hits:
            counts[h] = counts.get(h, 0) + 1
        log(f"MATCH\t{n.source}\t{' / '.join(hits)}\t{n.title}\t{n.org}\t{n.track}\t{n.agency_group}\t{n.program}\t{it.kind}")
    for h, c in sorted(counts.items(), key=lambda x: -x[1]):
        log(f"KWCOUNT\t{c}\t{h}")
    log("::endgroup::")


def split_by_mail(items: list[Item], mails) -> list[tuple[object, list[Item]]]:
    """구독자 1명의 공고를 메일별(예: 입찰 / 부처별)로 나눈다.

    공고(신규·진행 중)가 있는 메일만 보낸다. 모두 비었으면 '해당 공고 없음' 메일 1통만 보내
    프로그램이 돌고 있음을 알린다. mails 설정이 없으면 예전처럼 1통.
    """
    if not mails:
        return [(None, items)]
    parts = [(m, [i for i in items if i.notice.track in m.tracks]) for m in mails]
    with_items = [(m, its) for m, its in parts if its]
    return with_items or [parts[0]]


TEST_DAYS = 7     # 테스트 메일의 수집 기간
OPEN_LOOKBACK_DAYS = 60   # 부처별(R&D·바우처) 출처는 아직 모집 중인 지난 공고까지 모으려고 60일 전부터 조회


def run_weekly(cfg: AppConfig, env, today: date, out_dir: Path, state_dir: Path, *, dry_run: bool,
               adapter_factory=create_adapter, mailer_factory=Mailer, test: bool = False,
               manual_send: bool = False) -> int:
    """test=True: 최근 7일 공고로 운영자 본인(ADMIN_EMAIL과 같은 주소의 구독자) 메일을 만들어 운영자에게만 보낸다.
    (그런 구독자가 없으면 모든 구독자의 메일을 운영자에게 보낸다)
    구독자에게는 보내지 않고 실행 상태(state/)도 바꾸지 않는다."""
    last_run = st.load_last_run(state_dir / "last_run.json")
    if not dry_run and not test and not manual_send and env.get("RUN_TRIGGER") == "schedule" and last_run == today:
        # 예약 실행을 두 번 걸어 두었으므로(지연 대비), 오늘 이미 보냈으면 두 번째는 건너뛴다
        log(f"오늘({today}) 이미 발송했습니다. 예약 실행을 건너뜁니다")
        return 0
    since, until = st.collection_window(last_run, today)
    if manual_send:
        # 수시 발송: 정기 발송과 같은 모양으로 최근 7일 공고를 담아 구독자 전원에게 지금 보낸다
        since, until = today - timedelta(days=TEST_DAYS), today
    if test:
        since, until = today - timedelta(days=TEST_DAYS), today
        admins = find_addresses(env.get("ADMIN_EMAIL", ""))
        if not admins:
            log("테스트 메일을 받을 주소가 없습니다. Secrets의 ADMIN_EMAIL에 메일 주소를 넣어 주세요")
            return 1
    mode_name = '테스트' if test else '수시 발송' if manual_send else '미리보기' if dry_run else '정상'
    log(f"수집 기간: {since} ~ {until} ({mode_name} 모드)")
    try:
        subs = _subscribers(cfg, env, dry_run)
    except SubscriberError as exc:
        log(f"구독자 목록 오류: {exc}")
        if not dry_run:
            admin_error(env, "구독자 목록 오류", [str(exc)], mailer_factory)
        return 1

    if test:
        # 테스트는 운영자 본인 메일만: 구독자 중 ADMIN_EMAIL과 주소가 같은 사람의 메일만 만든다
        admin_set = {a.lower() for a in admins}
        mine = [s for s in subs if s.email.strip().lower() in admin_set]
        if mine:
            subs = mine
        else:
            log("구독자 중 ADMIN_EMAIL과 같은 주소가 없어 모든 구독자의 메일을 운영자에게 보냅니다")

    prev_health = st.load_health(state_dir / "source_health.json")
    bid_tracks = {t for m in cfg.groups.mails if not m.programs for t in m.tracks}

    def since_for(src) -> date:
        # 입찰: 지난 실행 이후 새 공고만. 부처별: 아직 모집 중인 지난 공고까지 (마감 지난 공고는 뒤에서 걸러짐)
        base = st.catch_up_since(since, until, prev_health.get(src.id))
        if cfg.groups.mails and src.track not in bid_tracks:
            return min(base, today - timedelta(days=OPEN_LOOKBACK_DAYS))
        return base

    results = collect(cfg, env, since, until, adapter_factory=adapter_factory, health=prev_health,
                      since_for=since_for)
    health = next_health(results, prev_health)
    alerts = source_alert_lines(results, health)
    for line in alerts:
        log(f"출처 확인 필요: {line}")
    table = source_table(results)
    log(table)
    write_summary(env, f"## 출처별 수집 결과 ({since} ~ {until})\n\n" + table)
    failed = [r.source.name for r in results if r.status == "실패"]
    if results and len(failed) == len(results):
        log("모든 출처 수집 실패 → 구독자 메일을 보내지 않습니다")
        if not dry_run:
            admin_error(env, "모든 출처 수집 실패", [f"{r.source.name}: {r.error}" for r in results], mailer_factory)
        return 1

    portal = {s.id for s in cfg.sources if s.group == cfg.groups.portal_group}
    pool = [n for r in results for n in r.notices]
    title_only = {t.name for t in cfg.groups.tracks if t.dedupe_by_title}
    pool = dedupe_cross_source(drop_expired(dedupe_same_uid(pool), today), portal, title_only)
    # 중복 정리가 끝난 뒤, 메일에서 보일 섹션을 출처 설정(options.display_group)대로 바꾼다
    # 예) 기업마당: 중복 판별은 공고기관(중기부 등)으로 하고, 메일에서는 '기타 기관'에 모아 보여 준다
    shown = {s.id: str(s.options.get("display_group")) for s in cfg.sources if s.options.get("display_group")}
    pool = [replace(n, agency_group=shown[n.source]) if n.source in shown else n for n in pool]
    # 마감일이 없는 부처별 공고는 게시 후 4주까지만 '모집 중'으로 본다 (60일 전부터 모아 왔으므로)
    stale = today - timedelta(days=ONGOING_NO_DEADLINE_DAYS)
    bid = {t for m in cfg.groups.mails if not m.programs for t in m.tracks}
    pool = [n for n in pool if n.track in bid or not cfg.groups.mails
            or n.deadline is not None or not n.posted_at or n.posted_at >= stale]
    seen = st.load_seen(state_dir / "seen.json")
    # 지난주까지 보낸 공고(seen)도 지금 설정의 표시 섹션을 따른다 (설정을 바꾼 뒤 예전 섹션에 남지 않게)
    for e in seen.values():
        if e.notice.source in shown:
            e.notice = replace(e.notice, agency_group=shown[e.notice.source])
        elif e.notice.source in portal:
            e.notice = replace(e.notice, agency_group=assign_group(e.notice.org, cfg.groups, e.notice.ministry))
    full_seen = seen
    if test or manual_send:
        # 수집 기간(최근 7일) 안에 이미 보낸 공고도 '신규'로 다시 보여 주어 실제 주간 메일과 같은 모양을 만든다
        seen = {u: e for u, e in seen.items() if e.first_sent < since}
    log(f"정리된 공고 {len(pool)}건, 구독자 {len(subs)}명")

    rules = PickRules.from_groups(cfg.groups)
    # 메일 푸터의 회신 주소: 저장소(공개)에 주소를 적지 않도록 Secrets에서 읽는다
    contact = next(iter(find_addresses(env.get("MAIL_REPLY_TO", "")) or find_addresses(env.get("ADMIN_EMAIL", ""))), "")
    outgoing: list[tuple[Subscriber, list[Item], str, str, str, str]] = []
    for sub in subs:
        items = select_for_subscriber(pool, seen, sub, cfg.keywords, today, since=since, rules=rules)
        for mail, mail_items in split_by_mail(items, cfg.groups.mails):
            report = build_report(mail_items, sub.categories, cfg.groups, today, since, until, failed,
                                  cfg.manual_sources, mail, programs=sub.programs)
            report.contact = contact
            html, text = render(report)
            subject = f"[테스트 · {sub.name} 메일] {report.subject}" if test else report.subject
            outgoing.append((sub, mail_items, subject, html, text, mail.name if mail else ""))
            log(f"- {sub.name}: {report.subject}")
        if dry_run:
            log_match_detail(sub.name, items)

    if dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        for i, (sub, _, subject, html, text, kind) in enumerate(outgoing, 1):
            stem = out_dir / f"{i:02d}_{_safe_name(sub.name)}{'_' + _safe_name(kind) if kind else ''}"
            stem.with_suffix(".html").write_text(html, encoding="utf-8")
            stem.with_suffix(".txt").write_text(f"제목: {subject}\n\n{text}", encoding="utf-8")
        log(f"미리보기 파일 {len(outgoing)}개 저장: {out_dir}")
        return 0

    try:
        settings = MailSettings.from_env(env)
    except MailError as exc:
        log(str(exc))
        return 1
    if test:
        sent = 0
        try:
            with mailer_factory(settings) as m:
                for _sub, _items, subject, html, text, _kind in outgoing:
                    for admin in admins:
                        m.send(build_message(settings, admin, subject, html, text))
                        sent += 1
        except MailError as exc:
            log(f"테스트 메일 발송 실패: {exc}")
            return 1
        log(f"테스트 메일 {sent}통을 운영자(ADMIN_EMAIL)에게 보냈습니다. 구독자 발송·상태 갱신은 하지 않았습니다")
        return 0

    send_failed: list[str] = []
    sent_items: list[Item] = []
    try:
        with mailer_factory(settings) as m:
            for sub, items, subject, html, text, kind in outgoing:
                who = f"{sub.name}({kind})" if kind else sub.name
                try:
                    m.send(build_message(settings, sub.email, subject, html, text))
                    sent_items += items
                    log(f"발송 완료: {who}")
                except MailError as exc:
                    send_failed.append(f"{who}: {exc}")
                    log(f"발송 실패: {who}: {exc}")
    except MailError as exc:
        log(f"메일 서버 오류: {exc}")
        admin_error(env, "메일 발송 실패", [str(exc)], mailer_factory)
        return 1

    if send_failed:
        # 일부만 성공하면 상태를 갱신하지 않는다(다음 실행에서 같은 기간을 다시 보냄)
        admin_error(env, "일부 구독자 발송 실패", send_failed, mailer_factory)
        return 1

    new_seen = st.prune_seen(update_seen(full_seen, sent_items, today), today)
    st.save_seen(new_seen, state_dir / "seen.json")
    if manual_send:
        # 보낸 공고만 기록하고 '마지막 실행일'은 그대로 둔다 → 다음 정기 발송의 수집 기간이 줄지 않고,
        # 이번에 보낸 공고는 다음 정기 메일에서 카드가 아니라 '진행 중' 목록으로 나온다
        log(f"수시 발송 완료: seen {len(new_seen)}건 기록, 정기 발송 일정·수집 기간은 바꾸지 않음")
        return 0
    st.save_last_run(today, state_dir / "last_run.json")
    st.save_health(health, state_dir / "source_health.json")
    if alerts:
        admin_error(env, f"출처 확인 필요 {len(alerts)}건", alerts, mailer_factory,
                    subject=f"[R&D Noti] 출처 확인 필요 {len(alerts)}건", footer=ALERT_FOOTER)
    log(f"상태 갱신 완료: seen {len(new_seen)}건, 마지막 성공 실행일 {today}")
    return 0


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="R&D Noti 주간 공고 메일")
    p.add_argument("--mode", choices=["normal", "dry-run", "test", "send", "check_sources", "validate"],
                   default=os.environ.get("RUN_MODE") or "dry-run")
    p.add_argument("--today", help="기준일 YYYY-MM-DD (테스트용, 기본은 한국 시간 오늘)")
    p.add_argument("--out", default=str(ROOT / "output"))
    args = p.parse_args(argv)
    env = {k: v.strip() for k, v in os.environ.items()}   # Secrets 끝에 섞여 든 줄바꿈·빈칸 제거
    mask_in_actions(env)
    today = date.fromisoformat(args.today) if args.today else st.today_kst()
    try:
        cfg = load_config()
    except ConfigError as exc:
        # 설정 파일(config/*.yaml)을 잘못 고친 경우: 무엇이 틀렸는지 로그·요약·운영자 메일로 알린다
        log(f"설정 파일 오류: {exc}")
        write_summary(env, f"## 설정 파일 오류\n\n{exc}")
        if args.mode == "normal":
            admin_error(env, "설정 파일 오류", [str(exc), "config/ 폴더의 파일을 고친 뒤 다시 실행하세요."])
        return 1
    if args.mode == "validate":
        on = sum(1 for s in cfg.sources if s.enabled)
        words = sum(len(c.keywords) for c in cfg.keywords.categories.values())
        msg = (f"설정 파일 정상: 출처 {len(cfg.sources)}곳(켜짐 {on}), "
               f"분류 {len(cfg.keywords.categories)}개, 키워드 {words}개")
        log(msg)
        write_summary(env, "## " + msg)
        return 0
    out = Path(args.out)
    if args.mode == "check_sources":
        return run_check_sources(cfg, env, today, out)
    return run_weekly(cfg, env, today, out, st.STATE_DIR, dry_run=(args.mode == "dry-run"),
                      test=(args.mode == "test"), manual_send=(args.mode == "send"))


if __name__ == "__main__":
    sys.exit(main())

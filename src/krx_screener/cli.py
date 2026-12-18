"""krx-screener 명령줄 진입점."""

from __future__ import annotations

import ipaddress
import json
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import pandas as pd
import psycopg
import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from krx_screener import db, listing
from krx_screener import server as web
from krx_screener import universe as uni
from krx_screener.analysis import (
    DONE,
    SKIPPED,
    AnalysisError,
    AnalysisOutcome,
    rating_label,
    server_accepts,
)
from krx_screener.analysis_queue import PENDING, AnalysisQueue, QueueEntry, QueueRow
from krx_screener.api import STALE_SCHEMA
from krx_screener.asof import REFERENCE_CODE, AsOfError, resolve_as_of
from krx_screener.config import Config, ConfigError, load_config
from krx_screener.db import DatabaseError
from krx_screener.externals import Externals
from krx_screener.flow import REASON_LABELS, STATUS_LABELS
from krx_screener.outcomes import (
    HORIZONS,
    LIMITATIONS,
    NO_PRICE,
    OK,
    Outcome,
    compute,
    days_after,
    group_stats,
)
from krx_screener.outcomes import PENDING as PENDING_OUTCOME
from krx_screener.prices import PriceFetchError, PriceStore
from krx_screener.processing import RECOVERED_MESSAGE
from krx_screener.repository import Item, Session, SessionRepository
from krx_screener.results import load_done_analysis, write_analysis, write_results
from krx_screener.screen import condition_names, lookback_days

app = typer.Typer(help="코스피·코스닥 전종목에서 분석 후보를 규칙으로 고르는 도구", no_args_is_help=True)
console = Console()

# 제안서의 기본 가정. `universe` 명령이 "가정 시 남는 수" 를 계산할 때만 쓰며 확정 규칙이 아니다.
_ASSUMED_EXCLUDE = ["is_preferred", "is_spac", "is_managed", "is_zero_volume", "is_new_listing"]

_KIND_NAMES = {
    "preferred": "우선주",
    "spac": "스팩",
    "managed": "관리종목",
    "new_listing": "신규상장",
    "reit": "리츠",
    "caution": "투자주의환기",
    "foreign": "외국기업",
}

_CONDITION_LABELS = {
    "avg_trading_value": "평균 거래대금(근사) 하한 미달",
    "rsi": "RSI 과열",
}



@app.callback()
def main() -> None:
    """krx-screener."""


def _today_kst() -> date:
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


@dataclass(frozen=True)
class CliDeps:
    """명령이 바깥 세계와 닿는 곳: 외부 경계(``Externals``, 웹과 같은 것)와 오늘 날짜.

    실제로는 ``server.real_externals`` 와 한국 시각의 오늘을 쓴다. 테스트는 명령을 부를 때
    ``CliRunner().invoke(app, args, obj=CliDeps(...))`` 로 가짜를 넘긴다 (웹의 ``Dependencies`` 와 같은 방식).
    ``externals`` 는 설정을 받아 만든다 (분석 서버 주소가 설정에 있다. 설정이 없는 명령은 ``None``).
    """

    externals: Callable[[Config | None], Externals]
    today: Callable[[], date]


def _deps(ctx: typer.Context) -> CliDeps:
    return ctx.obj if isinstance(ctx.obj, CliDeps) else CliDeps(externals=web.real_externals, today=_today_kst)


def _parse_date(text: str | None) -> date | None:
    if text is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        console.print(f"[red]날짜 형식이 올바르지 않습니다: {text} (예: 2026-11-06)[/red]")
        raise typer.Exit(2) from None


@app.command()
def universe(
    ctx: typer.Context,
    as_of: Annotated[
        str | None, typer.Option("--date", help="신규상장 판정 기준일 (YYYY-MM-DD, 기본값: 오늘)")
    ] = None,
) -> None:
    """전종목 목록을 받아 종류별 개수를 보여준다. 제외 규칙은 정하지 않는다."""
    deps = _deps(ctx)
    base = _parse_date(as_of) or deps.today()

    try:
        classified = uni.classify(deps.externals(None).listing(), base)
    except uni.UniverseFetchError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None

    console.print(f"기준일 {base} · 코스피·코스닥 전종목 {len(classified):,}개 (KONEX 제외)")
    markets = uni.count_by_market(classified)
    console.print("시장별: " + " · ".join(f"{k} {v:,}" for k, v in sorted(markets.items())))

    table = Table(title="종류별 개수 (한 종목이 여러 종류에 속할 수 있음)")
    table.add_column("종류")
    table.add_column("개수", justify="right")
    for item in uni.count_kinds(classified):
        table.add_row(item.label, f"{item.count:,}")
    console.print(table)

    left = uni.remaining_after(classified, _ASSUMED_EXCLUDE)
    labels = ", ".join(uni.KIND_LABELS[k] for k in _ASSUMED_EXCLUDE)
    console.print(f"가정(미확정): {labels} 제외 시 남는 종목 {left:,}개 (겹침 반영)")


@app.command()
def run(
    ctx: typer.Context,
    as_of: Annotated[
        str | None, typer.Option("--date", help="기준일 (YYYY-MM-DD, 기본값: 직전 영업일)")
    ] = None,
    config_path: Annotated[Path, typer.Option("--config", help="설정 파일")] = Path("config.yaml"),
    out: Annotated[Path, typer.Option("--out", help="결과 폴더")] = Path("results"),
    cache: Annotated[Path, typer.Option("--cache", help="시세 캐시 폴더")] = Path("cache"),
    refresh: Annotated[
        bool, typer.Option("--refresh", help="캐시를 읽지 않고 시세를 다시 받아 덮어쓴다")
    ] = False,
    workers: Annotated[int, typer.Option("--workers", min=1, max=16, help="동시 조회 수")] = 8,
    limit: Annotated[
        int | None, typer.Option("--limit", min=1, help="앞에서 N개 종목만 처리 (점검용)")
    ] = None,
) -> None:
    """1단계 필터를 실행하고 결과를 results/<기준일>/ 에 저장한다."""
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None

    deps = _deps(ctx)
    externals = deps.externals(config)
    today = deps.today()
    try:
        base = resolve_as_of(today, _parse_date(as_of), externals.prices)
    except AsOfError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    if base == today:
        console.print("[yellow]기준일이 오늘입니다. 장 마감 전이면 종가가 확정되지 않았고 캐시도 쓰지 않습니다.[/yellow]")

    # 목록 뽑기의 단계(분류 → 1단계 → 수급)는 웹과 같은 함수다 (listing). 명령줄은 결과를 파일과 대기열에 쓴다.
    try:
        classified = listing.classify_listing(externals, base, limit)
    except uni.UniverseFetchError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None

    console.print(f"기준일 {base} · 대상 목록 {len(classified):,}개")
    with Progress(
        TextColumn("시세 조회·판정"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
    ) as bar:
        task = bar.add_task("run", total=None)

        def on_progress(done: int, total: int) -> None:
            bar.update(task, completed=done, total=total)

        result = listing.screen(
            classified, externals, config, base, today, workers=workers, cache_dir=cache, refresh=refresh, progress=on_progress
        )

    # 1.5단계: 후보에만 수급 조회. 읽지 못한 종목은 항상 "미확인" 으로 남고 탈락하지 않는다.
    with Progress(
        TextColumn("수급 조회"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
    ) as flow_bar:
        flow_task = flow_bar.add_task("flow", total=None)

        def on_flow_progress(done: int, total: int) -> None:
            flow_bar.update(flow_task, completed=done, total=total)

        items = listing.attach_flow(
            result, externals, config, base, mode=config.flow.mode, workers=workers, progress=on_flow_progress
        )

    out_dir = write_results(result, config, out, datetime.now(ZoneInfo("Asia/Seoul")))
    _print_summary(result, config, out_dir)

    try:
        with _open_queue() as queue:
            inserted = _register(queue, base.isoformat(), items, out_dir)
    except typer.Exit:
        console.print(
            "[yellow]결과 파일(candidates.csv, run.json)은 저장했지만 분석 대기열에는 등록하지 못했습니다. "
            "DB 를 확인한 뒤 `krx-screener analyze` 를 실행하면 후보 파일에서 등록합니다.[/yellow]"
        )
        raise
    console.print(
        f"분석 대기열에 후보 {len(result.candidates):,}개를 등록했습니다 (새로 {inserted:,}개). "
        "웹 화면의 세션 목록에도 보입니다."
    )


def _print_summary(result, config, out_dir: Path) -> None:
    funnel = Table(title=f"단계별 종목 수 (기준일 {result.as_of})")
    funnel.add_column("단계")
    funnel.add_column("종목 수", justify="right")
    funnel.add_row("대상 목록", f"{result.listing_total:,}")
    funnel.add_row("종류 제외 후", f"{result.after_static:,}")
    funnel.add_row("거래정지 의심 제외", f"-{result.zero_volume_excluded:,}")
    funnel.add_row("판정 불가 (시세 조회 실패·부족)", f"-{len(result.undetermined):,}")
    funnel.add_row("필터 판정 대상", f"{result.evaluated:,}")
    if result.flow is not None and result.flow.mode == "filter":
        # 표시만 모드에서는 1단계 후보와 최종 후보가 같아서 줄을 늘리지 않는다.
        funnel.add_row("1단계 후보", f"{result.flow.stage1_candidates:,}")
        funnel.add_row("수급 약함 탈락", f"-{result.flow.dropped_by_filter:,}")
    funnel.add_row("[bold]후보[/bold]", f"[bold]{len(result.candidates):,}[/bold]")
    console.print(funnel)

    labels = dict(_CONDITION_LABELS)
    for name in condition_names(config.filters):
        if name.startswith("above_ma"):
            labels[name] = f"종가가 {name.removeprefix('above_ma')}일선 이하"
    drops = Table(title="탈락 사유 (첫 번째로 만족하지 못한 조건 / 조건별 독립 집계)")
    drops.add_column("조건")
    drops.add_column("첫 탈락", justify="right")
    drops.add_column("독립 집계", justify="right")
    for name in condition_names(config.filters):
        drops.add_row(labels[name], f"{result.drop_first[name]:,}", f"{result.fail_each[name]:,}")
    console.print(drops)

    if result.static_excluded_by_kind:
        kinds = " · ".join(
            f"{_KIND_NAMES.get(k, k)} {v:,}" for k, v in result.static_excluded_by_kind.items()
        )
        console.print(f"종류 제외(겹침 포함): {kinds}")
    if result.flow is not None:
        flow = result.flow
        counts = " · ".join(f"{STATUS_LABELS[k]} {v:,}" for k, v in flow.status_counts.items())
        mode = "표시만" if flow.mode == "mark" else "수급 약함 탈락"
        console.print(f"수급(최근 {flow.window_days}거래일, {mode}): {counts}")
        if flow.unconfirmed_by_reason:
            reasons = " · ".join(
                f"{REASON_LABELS.get(k, k)} {v:,}" for k, v in flow.unconfirmed_by_reason.items()
            )
            console.print(f"[yellow]수급 미확인 사유: {reasons} (run.json 에 종목별 사유)[/yellow]")
    console.print("[dim]거래대금은 종가 × 거래량 근사값입니다. 후보는 등급이 아니라 분석해 볼 만한 종목입니다.[/dim]")
    console.print(f"저장: {out_dir}/candidates.csv, run.json")


_STATUS_NAMES = {  # 분석 결과(AnalysisOutcome.status)의 이름. 이번 실행에서 막 끝난 종목을 보여줄 때 쓴다
    PENDING: "대기",
    DONE: "완료",
    "error": "오류",
    "timeout": "시간 초과",
    SKIPPED: "건너뜀",
}

# 대기열(DB)에 저장된 상태의 이름. 오류·시간 초과는 '실패' 와 사유로 합쳤고, 서버가 받지 않는 코드는 '건너뜀' 으로 보인다
_STATE_NAMES = {"pending": "대기", "running": "처리 중", "done": "완료", "failed": "실패", "skipped": "건너뜀"}


def _state_of(row: QueueRow) -> str:
    """목록에 보일 상태 이름의 키. 서버가 받지 않는 형식의 코드(소문자 등)는 실패가 아니라 건너뜀이다."""
    return "skipped" if row.state == "failed" and not server_accepts(row.code) else row.state


@contextmanager
def _open_queue():
    """분석 대기열(PostgreSQL)을 연다. DB 에 연결하지 못하거나 스키마가 오래됐으면 한국어로 알리고 종료 코드 1."""
    try:
        queue = AnalysisQueue.connect()
    except DatabaseError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    try:
        with queue:
            yield queue
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        console.print(f"[red]{STALE_SCHEMA}[/red]")
        raise typer.Exit(1) from None


def _latest_result_dir(out: Path) -> Path | None:
    """results/ 아래에서 candidates.csv 가 있는 가장 최근 기준일 폴더."""
    if not out.is_dir():
        return None
    dirs = [
        d for d in out.iterdir()
        if d.is_dir() and (d / "candidates.csv").exists() and _is_date(d.name)
    ]
    return max(dirs, key=lambda d: d.name) if dirs else None


def _is_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


# analyze 가 보내는 종목의 상태 (대기, 처리 중에 끊긴 것, 이전 시도 실패)
_NOT_FINISHED = {"pending", "running", "failed"}
# 한 번이라도 서버에 보낸 적이 있는 상태. 보내기 전에 서버의 끝난 분석을 먼저 찾는다 (대기 종목은 찾지 않는다, #127)
_SENT_BEFORE = {"running", "failed"}


def _entries(items: list[Item]) -> list[QueueEntry]:
    """세션 종목(목록 뽑기·후보 파일에서 ``listing.item_from_row`` 로 만든 것)을 대기열 항목으로. 순번은 종목의 순번."""
    return [
        QueueEntry(
            i.code, i.name, i.seq,
            flow_status=STATUS_LABELS[i.flow_status],
            market=i.market,
            close=i.close,
            avg_trading_value=i.avg_trading_value,
            rsi=i.rsi,
            foreign_net_5d=i.foreign_net_5d,
            institution_net_5d=i.institution_net_5d,
            is_caution=i.is_caution,
            is_foreign=i.is_foreign,
            trend_above_long_ma=i.trend_above_long_ma,
            trend_long_ma_rising=i.trend_long_ma_rising,
            trend_above_year_low=i.trend_above_year_low,
            trend_near_year_high=i.trend_near_year_high,
        )
        for i in items
    ]


_LEGACY_FLOW_WINDOW = 5  # run.json 에 수급 기간이 없을 때 예전처럼 읽는 칸 (foreign_net_5d)


def _flow_window(out_dir: Path) -> int:
    """후보 파일을 만든 실행의 수급 기간 (같은 폴더 ``run.json``). 적혀 있지 않으면 예전처럼 5 (``foreign_net_5d`` 칸).

    그 기간의 칸이 파일에 없으면 ``item_from_row`` 가 순매수 합계를 빈 값으로 둔다 (지어내지 않는다).
    """
    try:
        info = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
        window = (info.get("flow") or {}).get("window_days")
    except (OSError, ValueError, AttributeError):
        return _LEGACY_FLOW_WINDOW
    is_days = isinstance(window, int) and not isinstance(window, bool) and window > 0
    return window if is_days else _LEGACY_FLOW_WINDOW


def _register(queue: AnalysisQueue, trade_date: str, items: list[Item], out_dir: Path) -> int:
    """후보를 대기열에 넣는다 (여러 번 넣어도 안전). 새로 들어간 종목 수를 돌려준다.

    이 기준일을 처음 넣는 경우에만, DB 도입 전 방식(analysis.csv)으로 끝난 결과를 가져온다.
    """
    entries = _entries(items)
    inserted = queue.enqueue(trade_date, entries)
    if entries and inserted == len(entries):
        queue.import_done(trade_date, load_done_analysis(out_dir))
    return inserted


def _waiting(queue: AnalysisQueue, trade_date: str) -> list[QueueRow]:
    """아직 안 끝난 종목 (대기 + 처리 중에 끊긴 것 + 이전 시도 실패), 거래대금 큰 순서. 보내지 않는 코드는 뺀다."""
    return [r for r in queue.all_rows(trade_date) if r.state in _NOT_FINISHED and server_accepts(r.code)]


def _plan(rows: list[QueueRow], redo: bool) -> list[tuple[QueueRow, str]]:
    """각 후보를 reuse(끝난 결과 재사용) / skip(보내지 않음) / send(보냄) 로 나눈다.

    ``redo`` 면 끝난 종목도 다시 보내지만, 새 결과가 나오기 전까지 기존 등급은 DB 에 그대로 있다.
    """
    plan = []
    for r in rows:
        if not server_accepts(r.code):
            action = "skip"
        elif r.state == DONE and not redo:
            action = "reuse"
        else:
            action = "send"
        plan.append((r, action))
    return plan


@app.command()
def analyze(
    ctx: typer.Context,
    count: Annotated[
        int,
        typer.Option("--count", min=1, help="이번에 처리할 종목 수 (필수)"),
    ],
    offset: Annotated[
        int,
        typer.Option("--offset", min=0, help="목록 앞에서 건너뛸 개수 (거래대금 큰 순서, 기본 0)"),
    ] = 0,
    as_of: Annotated[
        str | None, typer.Option("--date", help="기준일 (기본값: 가장 최근 결과 폴더)")
    ] = None,
    config_path: Annotated[Path, typer.Option("--config", help="설정 파일")] = Path("config.yaml"),
    out: Annotated[Path, typer.Option("--out", help="결과 폴더")] = Path("results"),
    yes: Annotated[bool, typer.Option("--yes", help="확인 질문 없이 진행")] = False,
    redo: Annotated[
        bool, typer.Option("--redo", help="이전에 끝난 분석도 다시 보낸다 (쿼터를 다시 씀)")
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="아무것도 보내지 않고 대상 목록과 예상 시간만 보여준다"),
    ] = False,
) -> None:
    """후보를 TradingAgents-KR 로 보내 전체 분석을 돌리고 등급을 모은다.

    종목마다 몇 분이 걸리고 Max 플랜 쿼터를 쓴다. 한 번에 하나씩 순서대로 보내고, 끝나는 즉시
    대기열(PostgreSQL, 환경변수 KRX_SCREENER_DATABASE_URL)에 적는다. 같은 대기열은 웹 화면의 세션 목록에도 보이고,
    웹 화면이나 다른 analyze 가 처리 중이면 시작하지 않는다.
    `--offset 0 --count 20` 은 목록의 1~20번, `--offset 20 --count 20` 은 21~40번이다.
    이미 끝난 종목은 다시 보내지 않는다.
    `--dry-run` 이면 서버에 연결하지도 않고 쿼터도 쓰지 않는다 (대기열에 목록만 등록).
    """
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None

    requested = _parse_date(as_of)
    out_dir = out / requested.isoformat() if requested else _latest_result_dir(out)
    if out_dir is None or not (out_dir / "candidates.csv").exists():
        console.print("[red]후보 파일이 없습니다. 먼저 `krx-screener run` 을 실행하세요.[/red]")
        raise typer.Exit(1)

    try:
        candidates = pd.read_csv(out_dir / "candidates.csv", dtype={"code": str})
        window = _flow_window(out_dir)
        rows = candidates.to_dict("records") if not candidates.empty else []
        items = [listing.item_from_row(seq, row, window) for seq, row in enumerate(rows, start=1)]  # code·name 칸이 없으면 KeyError
    except (OSError, KeyError, ValueError, pd.errors.ParserError):
        console.print(f"[red]후보 파일을 읽지 못했습니다: {out_dir / 'candidates.csv'}[/red]")
        raise typer.Exit(1) from None

    trade_date = out_dir.name
    externals = _deps(ctx).externals(config)
    state_log_root = externals.state_log_root  # 에이전트별 등급을 읽는 서버의 로그 폴더 (웹 처리와 같은 규칙)
    with _open_queue() as queue:
        _register(queue, trade_date, items, out_dir)
        rows = queue.rows(trade_date, count, offset)
        if not rows:
            console.print(
                f"{offset + 1}번부터는 종목이 없습니다 (후보 목록은 {len(candidates):,}개). "
                "아무것도 보내지 않았습니다."
            )
            return
        plan = _plan(rows, redo)
        n_send = sum(1 for _, a in plan if a == "send")
        n_reuse = sum(1 for _, a in plan if a == "reuse")
        n_skip = sum(1 for _, a in plan if a == "skip")
        console.print(
            f"기준일 {trade_date} · 후보 {len(candidates):,}개 중 {rows[0].rank}~{rows[-1].rank}번 "
            f"{len(rows)}개 — 보낼 것 {n_send}개 · 이전 결과 재사용 {n_reuse}개 · "
            f"건너뜀(서버가 받지 않는 코드) {n_skip}개"
        )
        if dry_run:
            _print_dry_run(queue, plan)
            return

        client = externals.analysis
        if n_send:
            if not queue.lock(trade_date):  # 웹 화면이나 다른 analyze 가 같은 목록을 처리 중이면 같은 종목을 두 번 보내게 된다
                console.print(
                    "[red]이 기준일의 목록을 지금 처리 중입니다 (웹 화면이나 다른 analyze). "
                    "끝난 뒤에 다시 실행하세요. 아무것도 보내지 않았습니다.[/red]"
                )
                raise typer.Exit(1)
            console.print(
                f"[yellow]종목마다 몇 분이 걸리고 Max 플랜 쿼터를 씁니다 "
                f"(effort: {config.analysis.effort}, 서버: {config.analysis.base_url}).[/yellow]"
            )
            if not yes and not typer.confirm("계속할까요?"):
                console.print("중단했습니다. 아무것도 보내지 않았습니다.")
                raise typer.Exit(1)
            try:
                client.check_health()
            except AnalysisError as exc:
                console.print(f"[red]{exc}[/red]")
                raise typer.Exit(1) from None

        interrupted = False
        for index, (row, action) in enumerate(plan, start=1):
            if action == "send":
                redo_done = row.state == DONE  # --redo 로 다시 보내는 끝난 종목: 끝난 채로 두고, 실패해도 등급 유지
                try:
                    # 웹 처리와 같은 순서. 한 번이라도 보낸 적이 있는 종목(실패·처리 중에 끊김)은 서버의 끝난 분석을 먼저 찾는다 (#127)
                    outcome = queue.process(
                        trade_date, row.code, row.name, client, config.analysis, state_log_root,
                        recover=row.state in _SENT_BEFORE, redo_done=redo_done,
                    )
                except KeyboardInterrupt:
                    interrupted = True
                    break
                if redo_done and outcome.status != DONE:
                    note = f"재분석 실패, 기존 등급 유지 ({outcome.elapsed_seconds or 0:.0f}초)"  # 재지 않았으면(None) 예전처럼 0초 (#132)
                else:
                    write_analysis(out_dir, queue.all_outcomes(trade_date))  # 끝나는 즉시 DB 에 적었다
                    note = outcome.message if outcome.message == RECOVERED_MESSAGE else f"{outcome.elapsed_seconds or 0:.0f}초"
            else:
                outcome = row.to_outcome()
                note = "재사용" if action == "reuse" else "보내지 않음"
            result_text = (
                rating_label(outcome.decision) if outcome.status == DONE
                else f"{_STATUS_NAMES.get(outcome.status, outcome.status)}: {outcome.message}"
            )
            console.print(
                f"[{index}/{len(plan)}] {row.code} {row.name} → {result_text} ({note})",
                highlight=False,
            )

        if interrupted:
            console.print("[yellow]중단했습니다. 지금까지의 결과는 DB 에 저장했습니다. "
                          "다시 실행하면 이어서 합니다.[/yellow]")
        flow = {r.code: r.flow_status for r in rows}
        codes = {r.code for r in rows}
        outcomes = [o for o in queue.all_outcomes(trade_date) if o.code in codes]
        _print_analysis_summary(outcomes, flow, out_dir)
        left = len(_waiting(queue, trade_date))
        next_offset = offset + count
        if next_offset < len(candidates):
            console.print(
                f"목록 전체에서 안 끝난 종목 {left}개. 다음 구간: "
                f"krx-screener analyze --offset {next_offset} --count {count}"
            )
        else:
            console.print(f"목록 끝까지 왔습니다. 안 끝난 종목 {left}개.")
    if interrupted:
        raise typer.Exit(130)


def _print_analysis_summary(
    outcomes: list[AnalysisOutcome], flow: dict[str, str], out_dir: Path
) -> None:
    counts: dict[str, int] = {}
    for o in outcomes:
        label = _STATUS_NAMES.get(o.status, o.status)
        counts[label] = counts.get(label, 0) + 1
    console.print("분석 결과: " + (" · ".join(f"{k} {v}" for k, v in counts.items()) or "없음"))

    ratings: dict[str, int] = {}
    for o in outcomes:
        if o.status == DONE:
            label = rating_label(o.decision)
            ratings[label] = ratings.get(label, 0) + 1
    if ratings:
        console.print("등급 분포: " + " · ".join(f"{k} {v}" for k, v in ratings.items()))

    targets = [o for o in outcomes if o.is_target]
    show_flow = any(flow.values())
    table = Table(title="최종 등급이 매수·비중 확대인 종목")
    table.add_column("종목코드")
    table.add_column("종목명")
    table.add_column("등급")
    if show_flow:
        table.add_column("수급")
    for o in targets:
        cells = [o.code, o.name, rating_label(o.decision)]
        if show_flow:
            cells.append(flow.get(o.code, ""))
        table.add_row(*cells)
    if targets:
        console.print(table)
    else:
        console.print("최종 등급이 매수·비중 확대인 종목은 없습니다.")
    console.print("[dim]등급은 모델 분석의 결론이며 투자 성과를 보증하지 않습니다. 후보 목록으로 읽으세요.[/dim]")
    console.print(f"저장: {out_dir}/analysis.csv (DB 에서 내보낸 사본)")


@app.command("list")
def list_queue(
    as_of: Annotated[
        str | None, typer.Option("--date", help="기준일 (기본값: 대기열에 있는 가장 최근 기준일)")
    ] = None,
    state: Annotated[
        str | None,
        typer.Option("--state", help="이 상태만 보기: pending, running, done, failed, skipped"),
    ] = None,
    offset: Annotated[int, typer.Option("--offset", min=0, help="앞에서 건너뛸 개수")] = 0,
    count: Annotated[int | None, typer.Option("--count", min=1, help="보여줄 개수 (기본: 전부)")] = None,
) -> None:
    """분석 대기열의 전체 목록과 처리 여부를 보여준다.

    서버에 연결하지 않고 아무것도 바꾸지 않는다. 분석이 돌아가는 중에도 볼 수 있다.
    """
    if state is not None and state not in _STATE_NAMES:
        console.print(f"[red]--state 는 {', '.join(_STATE_NAMES)} 중 하나여야 합니다.[/red]")
        raise typer.Exit(2)
    requested = _parse_date(as_of)

    with _open_queue() as queue:
        trade_date = requested.isoformat() if requested else queue.latest_date()
        if trade_date is None:
            console.print("[red]대기열이 비어 있습니다. 먼저 `krx-screener run` 을 실행하세요.[/red]")
            raise typer.Exit(1)
        # 후보에서 빠져 기록으로만 남은(보관한) 종목은 목록에 나오지 않는다
        everyone = queue.all_rows(trade_date)

    if not everyone:
        console.print(f"[red]{trade_date} 기준의 목록이 없습니다.[/red]")
        raise typer.Exit(1)

    shown = [r for r in everyone if state is None or _state_of(r) == state]
    shown = shown[offset:] if count is None else shown[offset : offset + count]
    show_flow = any(r.flow_status for r in shown)

    table = Table(title=f"분석 목록 (기준일 {trade_date})")
    table.add_column("순번", justify="right")
    table.add_column("종목코드")
    table.add_column("종목명")
    if show_flow:
        table.add_column("수급")
    table.add_column("처리 여부")
    table.add_column("등급")
    table.add_column("소요", justify="right")
    for r in shown:
        cells = [str(r.rank), r.code, r.name]
        if show_flow:
            cells.append(r.flow_status)
        cells.append(_STATE_NAMES.get(_state_of(r), r.state))
        cells.append(rating_label(r.decision or None))
        cells.append(f"{r.elapsed_seconds:.0f}초" if r.elapsed_seconds else "")
        table.add_row(*cells)
    console.print(table)

    counts: dict[str, int] = {}
    for r in everyone:
        counts[_state_of(r)] = counts.get(_state_of(r), 0) + 1
    ordered = " · ".join(f"{_STATE_NAMES[s]} {counts[s]}" for s in _STATE_NAMES if s in counts)
    console.print(f"전체 {len(everyone)}개 — {ordered}")
    sendable = len(everyone) - counts.get("skipped", 0)
    console.print(f"진행: 완료 {counts.get(DONE, 0)} / 분석 가능 {sendable}")
    ratings: dict[str, int] = {}
    for r in everyone:
        if r.state == DONE:
            label = rating_label(r.decision or None) or "-"
            ratings[label] = ratings.get(label, 0) + 1
    if ratings:
        console.print("등급 분포: " + " · ".join(f"{k} {v}" for k, v in ratings.items()))
    if state is not None or offset or count is not None:
        console.print(f"[dim]표에는 {len(shown)}개만 보입니다 (필터·구간 적용). 요약은 전체 기준입니다.[/dim]")


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value * 100 + 0.0:+.1f}%"


_OUTCOME_REASONS = {PENDING_OUTCOME: "아직", NO_PRICE: "시세 없음"}


def _outcome_cells(outcome: Outcome) -> list[str]:
    if outcome.status != OK:
        reason = _OUTCOME_REASONS[outcome.status]
        return [reason, reason]
    return [_percent(outcome.ret), f"{_percent(outcome.mfe)} / {_percent(outcome.mae)}"]


def _pick_ranked_session(repo: SessionRepository, session_text: str | None, as_of: date | None) -> Session:
    if session_text is not None:
        try:
            session = repo.get_session(uuid.UUID(session_text))
        except ValueError:
            console.print(f"[red]세션 ID 형식이 올바르지 않습니다: {session_text}[/red]")
            raise typer.Exit(2) from None
        if session is None:
            console.print("[red]세션을 찾지 못했습니다.[/red]")
            raise typer.Exit(1)
        if session.ranked_at is None:
            console.print("[red]아직 정리하지 않은 세션입니다. 정리(순위 매기기)를 마친 세션만 볼 수 있습니다.[/red]")
            raise typer.Exit(1)
        return session
    session = repo.latest_ranked_session(as_of)
    if session is None:
        where = f"기준일 {as_of} 에 " if as_of else ""
        console.print(f"[red]{where}정리한 세션이 없습니다. 세션을 정리(순위 매기기)한 뒤에 볼 수 있습니다.[/red]")
        raise typer.Exit(1)
    return session


def _covers(frame: pd.DataFrame, as_of: date) -> bool:
    return not frame.empty and frame.index[0].date() <= as_of


@app.command()
def outcomes(
    ctx: typer.Context,
    session_text: Annotated[
        str | None, typer.Option("--session", help="세션 ID (기본: 가장 최근에 정리한 세션)")
    ] = None,
    as_of: Annotated[
        str | None, typer.Option("--date", help="이 기준일의 세션 중 가장 최근에 정리한 것 (YYYY-MM-DD)")
    ] = None,
    config_path: Annotated[Path, typer.Option("--config", help="설정 파일")] = Path("config.yaml"),
    cache: Annotated[Path, typer.Option("--cache", help="시세 캐시 폴더")] = Path("cache"),
    workers: Annotated[int, typer.Option("--workers", min=1, max=16, help="동시 조회 수")] = 8,
) -> None:
    """정리한 세션의 후보가 기준일 뒤 5·20거래일 동안 어떻게 움직였는지 평가점수·순위 구간별로 보여준다 (#91).

    시세만 읽는다. 분석 서버에 연결하지 않고(쿼터를 쓰지 않는다) DB 도 바꾸지 않는다. 결과는 저장하지 않는다.
    """
    if session_text is not None and as_of is not None:
        console.print("[red]--session 과 --date 는 함께 쓸 수 없습니다.[/red]")
        raise typer.Exit(2)
    requested = _parse_date(as_of)
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None

    try:
        conn = db.connect()
    except DatabaseError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    with conn:
        try:
            repo = SessionRepository(conn)
            session = _pick_ranked_session(repo, session_text, requested)
            items = repo.items(session.id)
            stale = repo.rank_is_stale(session.id)
        except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
            console.print(f"[red]{STALE_SCHEMA}[/red]")
            raise typer.Exit(1) from None

    deps = _deps(ctx)
    prices = deps.externals(config).prices
    today = deps.today()
    try:
        end = resolve_as_of(today, None, prices)
    except AsOfError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None

    base = session.as_of
    after: list[date] = []
    if end > base:
        # 같은 날짜 폴더의 캐시를 목록 뽑기도 읽으므로 그보다 짧은 구간으로 캐시를 만들지 않는다
        lookback = max(lookback_days(config.filters, config.trend), (end - base).days + 14)
        store = PriceStore(prices, end, lookback, cache, today=today)
        fresh = PriceStore(prices, end, lookback, cache, today=today, refresh=True)

        def history(code: str) -> pd.DataFrame | None:
            try:
                frame = store.get(code)
                return frame if _covers(frame, base) else fresh.get(code)  # 기준일을 담지 않은 캐시는 다시 받는다
            except PriceFetchError:
                return None

        calendar = history(REFERENCE_CODE)
        if calendar is None:
            console.print("[red]거래일을 확인하지 못했습니다 (삼성전자 시세 조회 실패).[/red]")
            raise typer.Exit(1)
        after = days_after(calendar, base)
        with Progress(
            TextColumn("시세 조회"), BarColumn(), TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(), console=console,
        ) as bar:
            task = bar.add_task("outcomes", total=len(items))
            results = compute(items, base, after, history, workers, lambda d, t: bar.update(task, completed=d))
    else:
        results = compute(items, base, after, lambda code: None, workers)

    console.print(
        f"세션 {session.id} · 기준일 {base} · 시세 기준 {end} (기준일 뒤 {len(after)}거래일 지남) · 후보 {len(items)}개"
    )
    if stale:
        console.print("[yellow]정리한 뒤에 다시 분석한 종목이 있어 순위가 낡았습니다. 다시 정리하면 순위가 바뀔 수 있습니다.[/yellow]")

    # 기간이 아직 안 지난 거래일 수는 열을 만들지 않고 아래에 문장으로 알린다 (모든 후보가 "아직" 이라 표만 넓어진다)
    shown = [n for n in HORIZONS if len(after) >= n]
    ordered = sorted(results, key=lambda r: (r.item.rank is None, r.item.rank or 0, r.item.seq))
    if shown:
        table = Table(title="후보별 사후 수익률 (종가 기준, 최대 상승 / 최대 하락)")
        table.add_column("순위", justify="right")
        table.add_column("종목코드", no_wrap=True)
        table.add_column("종목명", no_wrap=True)
        table.add_column("평가점수", justify="right")
        for n in shown:
            table.add_column(f"{n}일 수익률", justify="right")
            table.add_column(f"{n}일 최대 상승 / 하락", justify="right")
        for r in ordered:
            item = r.item
            score = "—" if item.score is None else f"{round(item.score, 2) + 0.0:+.2f}"
            cells = [str(item.rank) if item.rank else "—", item.code, item.name, score]
            for n in shown:
                cells += _outcome_cells(r.outcomes[n])
            table.add_row(*cells)
        console.print(table)

    for n in HORIZONS:
        if n not in shown:
            console.print(f"{n}거래일이 아직 지나지 않았습니다 (기준일 뒤 {len(after)}거래일). {n}일 결과는 비워 둡니다.")
            continue
        groups = group_stats(results, n)
        if not any(g.computed for g in groups):
            console.print(f"[yellow]{n}거래일 결과를 계산할 수 있는 후보가 없습니다 (시세를 읽지 못함).[/yellow]")
            continue
        summary = Table(title=f"{n}거래일 뒤 구간별 요약")
        for name in ("구간", "후보", "계산됨", "평균", "중앙값", "평균 최대 상승", "평균 최대 하락"):
            summary.add_column(name, justify="left" if name == "구간" else "right", no_wrap=name == "구간")
        for g in groups:
            summary.add_row(
                g.label, str(g.total), str(g.computed), _percent(g.mean), _percent(g.median),
                _percent(g.mean_mfe), _percent(g.mean_mae),
            )
        console.print(summary)

    for line in LIMITATIONS:
        console.print(f"[dim]· {line}[/dim]")


def _format_duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}시간 {minutes}분" if hours else f"{minutes}분"


def _print_dry_run(queue: AnalysisQueue, plan: list[tuple[QueueRow, str]]) -> None:
    """보낼 목록과 예상 시간을 보여준다. 서버에 연결하지 않고 분석 상태도 바꾸지 않는다."""
    to_send = [r for r, a in plan if a == "send"]
    show_flow = any(r.flow_status for r in to_send)
    table = Table(title=f"분석에 보낼 목록 {len(to_send)}개 (거래대금 큰 순서)")
    table.add_column("순번", justify="right")
    table.add_column("종목코드")
    table.add_column("종목명")
    if show_flow:
        table.add_column("수급")
    for r in to_send:
        table.add_row(str(r.rank), r.code, r.name, *([r.flow_status] if show_flow else []))
    console.print(table)

    if show_flow:
        counts: dict[str, int] = {}
        for r in to_send:
            counts[r.flow_status or "-"] = counts.get(r.flow_status or "-", 0) + 1
        console.print("수급 구성: " + " · ".join(f"{k} {v}" for k, v in counts.items()))

    known = queue.done_durations()
    if known and to_send:
        avg = sum(known) / len(known)
        console.print(
            f"예상 소요: 약 {_format_duration(avg * len(to_send))} "
            f"(끝난 {len(known)}개의 평균 {avg:.0f}초 기준, 종목마다 다름)"
        )
    elif to_send:
        console.print("예상 소요: 알 수 없음 (끝난 분석이 없어 시간을 잴 수 없음)")
    console.print("[dim]--dry-run: 서버에 연결하지 않았고 쿼터를 쓰지 않았습니다.[/dim]")


def _is_local_host(host: str) -> bool:
    """이 컴퓨터에서만 닿는 주소인가 (localhost, 127.x, ::1)."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="열 주소 (기본: 이 컴퓨터에서만)")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535, help="열 포트")] = web.DEFAULT_PORT,
    allow_remote: Annotated[
        bool, typer.Option("--allow-remote", help="이 컴퓨터 밖에서도 접속하게 연다 (로그인이 없어 권하지 않는다)")
    ] = False,
    config_path: Annotated[Path, typer.Option("--config", help="설정 파일")] = Path("config.yaml"),
    cache: Annotated[Path, typer.Option("--cache", help="시세 캐시 폴더")] = Path("cache"),
    frontend: Annotated[Path | None, typer.Option("--frontend", help="화면 폴더 (기본: 저장소의 frontend/)")] = None,
) -> None:
    """화면과 웹 API 를 한 주소에서 연다 (#26).

    DB 는 환경변수 KRX_SCREENER_DATABASE_URL, 분석 서버는 config.yaml 의 analysis.base_url 이다.
    DB 가 아직 없어도 서버는 뜨고 화면이 한국어 오류로 알려준다 (스키마: python -m krx_screener.db init).
    """
    if not _is_local_host(host) and not allow_remote:
        console.print(
            f"[red]{host} 로 열면 같은 네트워크의 누구나 접속해 분석(쿼터 사용)을 시작할 수 있습니다. "
            "이 서버에는 로그인이 없습니다.[/red]\n"
            "이 컴퓨터에서만 쓰려면 --host 를 빼고, 정말 열려면 --allow-remote 를 붙이세요."
        )
        raise typer.Exit(2)
    screen = frontend if frontend is not None else web.default_frontend_dir()
    if not (screen / "index.html").is_file():
        console.print(f"[red]화면 폴더를 찾지 못했습니다: {screen} (index.html 이 있는 폴더여야 합니다)[/red]")
        raise typer.Exit(1)
    if not (screen / "dist" / "app.js").is_file():  # 화면은 TypeScript 라 빌드해야 뜬다 (#65)
        console.print(
            f"[red]화면이 빌드되지 않았습니다: {screen / 'dist' / 'app.js'} 가 없습니다.[/red]\n"
            "저장소 폴더에서 `npm ci && npm run build` 를 한 번 실행하세요 (Node 22 이상이 필요합니다)."
        )
        raise typer.Exit(1)
    try:
        deps = web.build_dependencies(config_path, cache_dir=cache, frontend_dir=screen)
    except ConfigError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None

    import uvicorn

    from krx_screener.api import create_app

    shown = f"[{host}]" if ":" in host else host
    console.print(f"화면: http://{shown}:{port}/   (예시 데이터: http://{shown}:{port}/?mock=1)")
    if allow_remote and not _is_local_host(host):
        console.print("[yellow]주의: 이 서버에는 로그인이 없습니다. 접속하는 누구나 분석을 시작할 수 있습니다.[/yellow]")
    uvicorn.run(create_app(deps), host=host, port=port, log_level="info")

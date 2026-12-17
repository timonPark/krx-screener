"""`krx-screener outcomes` (#91): 정리한 세션의 후보별 사후 수익률과 구간별 요약을 보여 준다.

테스트 DB 의 세션을 읽고, 시세는 가짜로 바꾼다. 분석 서버에는 연결하지 않는다 (쿼터를 쓰지 않는다).
"""

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
from fakes import make_externals
from typer.testing import CliRunner

from krx_screener import cli
from krx_screener.config import load_config
from krx_screener.repository import Item, SessionRepository
from krx_screener.screen import lookback_days

AS_OF = date(2026, 11, 5)  # 목
TODAY = date(2026, 11, 17)  # 화 — 직전 거래일은 11-16(월), 기준일 뒤 7거래일
REPO_CONFIG = Path(__file__).resolve().parents[1] / "config.yaml"


def _weekdays(start: date, end: date) -> list[date]:
    days, d = [], start
    while d <= end:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def _frame(closes: dict[date, float]) -> pd.DataFrame:
    index = pd.DatetimeIndex([pd.Timestamp(d) for d in closes], name="Date")
    return pd.DataFrame({"Close": list(closes.values()), "Volume": 1000.0}, index=index)


def _rising(rate: float) -> pd.DataFrame:
    """기준일 100 에서 거래일마다 ``rate`` 만큼 바뀌는 종가 (기준일 전에는 100)."""
    closes = {}
    for d in _weekdays(date(2026, 7, 1), date(2026, 11, 16)):
        k = len([x for x in _weekdays(AS_OF, d) if x > AS_OF])
        closes[d] = 100.0 * (1 + rate * k)
    return _frame(closes)


class FakeFetch:
    def __init__(self, frames: dict[str, pd.DataFrame], failing: set[str] = frozenset()) -> None:
        self.frames = {"005930": _rising(0.0), **frames}
        self.failing = failing
        self.calls: list[tuple[str, date, date]] = []

    def __call__(self, code: str, start: date, end: date) -> pd.DataFrame:
        from krx_screener.prices import PriceFetchError

        self.calls.append((code, start, end))
        if code in self.failing or code not in self.frames:
            raise PriceFetchError("가짜 시세 조회 실패")
        frame = self.frames[code]
        return frame[(frame.index >= pd.Timestamp(start)) & (frame.index <= pd.Timestamp(end))]


# 명령에 넘기는 가짜 (world 가 채운다). 명령은 `obj` 로 받는다 (cli.CliDeps)
_OBJ: dict = {}


@pytest.fixture
def world(queue_db, monkeypatch, tmp_path):
    fetch = FakeFetch({"000010": _rising(0.02), "000020": _rising(-0.01), "000030": _rising(0.0)})
    deps = cli.CliDeps(externals=lambda config: make_externals(tmp_path / "state_logs", prices=fetch), today=lambda: TODAY)
    monkeypatch.setitem(_OBJ, "deps", deps)
    return fetch


def _organized_session(conn, as_of=AS_OF, organize=True):
    repo = SessionRepository(conn)
    session = repo.create_session(as_of)
    repo.add_items(
        session.id,
        [Item(seq=i, code=c, name=n, market="KOSPI") for i, (c, n) in enumerate(
            [("000010", "오른전자"), ("000020", "내린화학"), ("000030", "그대로"), ("000040", "실패종목")], start=1)],
    )
    for code, score in (("000010", 1.5), ("000020", -1.0), ("000030", 0.0)):
        repo.mark_done(session.id, code, decision="Hold", score=score, agents_rated=4, agents_total=4)
    repo.mark_failed(session.id, "000040", "시간 초과")
    if organize:
        repo.organize(session.id)
    return session


def _outcomes(tmp_path, *args):
    return CliRunner().invoke(
        cli.app, ["outcomes", "--config", str(REPO_CONFIG), "--cache", str(tmp_path / "cache"), *args],
        obj=_OBJ.get("deps"),
    )


def test_shows_each_candidates_return_after_five_trading_days(tmp_path, world, queue_db):
    _organized_session(queue_db)
    result = _outcomes(tmp_path)
    assert result.exit_code == 0, result.output
    out = result.output
    assert "기준일 2026-11-05" in out and "2026-11-16" in out and "7거래일" in out
    assert "오른전자" in out and "+10.0%" in out  # 5거래일 × 2%
    assert "내린화학" in out and "-5.0%" in out


def test_twenty_day_results_are_pending_not_zero(tmp_path, world, queue_db):
    _organized_session(queue_db)
    out = _outcomes(tmp_path).output
    assert "아직" in out
    assert "20거래일이 아직 지나지 않았습니다" in out


def test_summary_groups_and_limitations_are_shown(tmp_path, world, queue_db):
    _organized_session(queue_db)
    out = _outcomes(tmp_path).output
    for label in ("전체", "순위 상위 1/3", "평가점수 > 0", "평가점수 < 0", "순위 없음"):
        assert label in out
    flat = out.replace("\n", "")  # 긴 문장은 터미널 폭에서 줄이 바뀐다
    assert "상장폐지 종목은 목록에 없습니다" in flat
    assert "종가로 계산합니다" in flat
    assert "투자 권유가 아닙니다" in flat


def test_a_stock_whose_prices_cannot_be_read_shows_no_price(tmp_path, world, queue_db):
    world.failing = {"000040"}
    _organized_session(queue_db)
    out = _outcomes(tmp_path).output
    line = next(ln for ln in out.splitlines() if "실패종목" in ln)
    assert "시세 없음" in line and "0.0%" not in line


def test_default_is_the_latest_organized_session(tmp_path, world, queue_db):
    _organized_session(queue_db)
    _organized_session(queue_db, as_of=date(2026, 11, 12), organize=False)  # 더 최근이지만 정리 전
    out = _outcomes(tmp_path).output
    assert "기준일 2026-11-05" in out


def test_date_option_picks_the_organized_session_of_that_date(tmp_path, world, queue_db):
    _organized_session(queue_db)
    _organized_session(queue_db, as_of=date(2026, 11, 10))
    out = _outcomes(tmp_path, "--date", "2026-11-05").output
    assert "기준일 2026-11-05" in out


def test_an_unorganized_session_is_refused(tmp_path, world, queue_db):
    session = _organized_session(queue_db, organize=False)
    result = _outcomes(tmp_path, "--session", str(session.id))
    assert result.exit_code == 1
    assert "정리" in result.output


def test_no_organized_session_is_reported(tmp_path, world, queue_db):
    result = _outcomes(tmp_path)
    assert result.exit_code == 1
    assert "정리한 세션이 없습니다" in result.output


def test_session_and_date_together_are_refused(tmp_path, world, queue_db):
    session = _organized_session(queue_db)
    result = _outcomes(tmp_path, "--session", str(session.id), "--date", "2026-11-05")
    assert result.exit_code == 2


def test_price_cache_covers_at_least_the_screening_lookback(tmp_path, world, queue_db):
    """같은 날짜 폴더의 캐시를 나중에 목록 뽑기가 읽는다. 그보다 짧은 구간으로 캐시를 만들면 안 된다."""
    _organized_session(queue_db)
    _outcomes(tmp_path)
    config = load_config(REPO_CONFIG)
    needed = lookback_days(config.filters, config.trend)  # 목록 뽑기는 장기 추세(52주)까지 덮는다 (#93)
    cached = [(start, end) for _code, start, end in world.calls if end == date(2026, 11, 16)]  # 거래일 확인용 조회는 캐시하지 않는다
    assert cached
    for start, end in cached:
        assert (end - start).days >= needed


def test_a_shorter_cached_history_than_the_base_date_is_fetched_again(tmp_path, world, queue_db):
    _organized_session(queue_db)
    short = tmp_path / "cache" / "prices" / "2026-11-16"
    short.mkdir(parents=True)
    _frame({date(2026, 11, 13): 1.0, date(2026, 11, 16): 1.0}).to_csv(short / "000010.csv")  # 기준일을 담지 않은 캐시
    out = _outcomes(tmp_path).output
    line = next(ln for ln in out.splitlines() if "오른전자" in ln)
    assert "+10.0%" in line


def test_a_warning_is_shown_when_the_ranking_is_stale(tmp_path, world, queue_db):
    session = _organized_session(queue_db)
    SessionRepository(queue_db).mark_done(session.id, "000030", decision="Buy", score=2.0, agents_rated=4, agents_total=4)
    out = _outcomes(tmp_path).output
    assert "낡" in out

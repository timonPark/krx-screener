"""테스트용 도우미: 시세 생성, 명령줄 대기열의 상태 만들기."""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

import pandas as pd
import psycopg

from krx_screener.analysis import DONE, AnalysisOutcome
from krx_screener.processing import finish_item
from krx_screener.repository import NotFoundError, SessionRepository


def make_history(closes: list[float], volumes: list[float] | float, as_of: date) -> pd.DataFrame:
    """``as_of`` 로 끝나는 평일 일봉 (Close, Volume)."""
    index = pd.bdate_range(end=pd.Timestamp(as_of), periods=len(closes), name="Date")
    if not isinstance(volumes, list):
        volumes = [volumes] * len(closes)
    return pd.DataFrame({"Close": closes, "Volume": volumes}, index=index, dtype=float)


def make_listing(rows: list[dict]) -> pd.DataFrame:
    """전종목 목록 한 장. 기본값은 오래전에 상장한 평범한 코스피 보통주."""
    base = {"Market": "KOSPI", "Dept": None, "Volume": 100, "Amount": 1000, "ListingDate": "2000-01-01"}
    frame = pd.DataFrame([{**base, **row} for row in rows])
    frame["ListingDate"] = pd.to_datetime(frame["ListingDate"])
    return frame


def passing_closes(n: int = 80) -> list[float]:
    """완만한 상승 추세에 ±5 진동. 마지막 종가는 20·60일선 위, RSI 는 60 안팎."""
    return [1000 + 2 * i + (5 if i % 2 == 0 else -5) for i in range(n)]


def falling_closes(n: int = 80) -> list[float]:
    """완만한 하락 추세에 ±5 진동. 마지막 종가는 20·60일선 아래."""
    return [2000 - 2 * i + (5 if i % 2 == 0 else -5) for i in range(n)]


# --- 명령줄 대기열의 상태 만들기 (#131) ---
# 제품 코드는 종목을 processing.process_item 으로 처리한다 (#127). 테스트는 분석 서버 없이 상태만 만들 때 아래를 쓴다.


def cli_session_id(conn: psycopg.Connection, as_of: str) -> uuid.UUID:
    """기준일의 명령줄 대기열(``source = 'cli'`` 세션) 번호. 없으면 ``NotFoundError``."""
    row = conn.execute(
        "SELECT id FROM sessions WHERE source = 'cli' AND as_of = %s", (date.fromisoformat(as_of),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"분석 대기열이 없습니다: {as_of}. 먼저 `krx-screener run` 을 실행하세요.")  # 지운 AnalysisQueue 메서드와 같은 문구
    return row[0]


def record_outcome(conn: psycopg.Connection, as_of: str, outcome: AnalysisOutcome, *, state_log_root: Path) -> None:
    """분석 결과를 명령줄 대기열에 적는다: 끝났으면 웹 처리와 같게 등급·에이전트별 등급·점수·보고서 번호까지, 아니면 실패와 사유."""
    session_id = cli_session_id(conn, as_of)
    repo = SessionRepository(conn)
    if outcome.status == DONE:
        finish_item(conn, repo, session_id, outcome.code, date.fromisoformat(as_of), outcome, state_log_root)
    else:
        repo.mark_failed(session_id, outcome.code, outcome.message or "분석에 실패했습니다.")


def mark_running(conn: psycopg.Connection, as_of: str, code: str) -> None:
    """명령줄 대기열의 종목을 처리 중으로 표시한다 (처리하다 끊긴 상태를 만들 때)."""
    SessionRepository(conn).mark_running(cli_session_id(conn, as_of), code)

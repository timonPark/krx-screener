"""종목별 일봉 시세 조회와 날짜별 캐시.

데이터 소스는 FinanceDataReader 종목별 시세 (keyless, 영숫자 코드도 조회됨). 컬럼은 시가·고가·저가·
종가·거래량이며 **거래대금은 없다.** pykrx 의 날짜별 전종목 일괄 조회는 KRX 로그인 요구로 막혀 쓰지
않는다.

캐시: ``<cache_dir>/prices/<기준일>/<종목코드>.csv``. 같은 기준일로 다시 돌리면 네트워크를 쓰지 않는다.
기준일이 오늘이면 종가가 확정되지 않았을 수 있어 캐시를 읽지도 쓰지도 않는다.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

Fetcher = Callable[[str, date, date], pd.DataFrame]

_COLUMNS = ["Close", "Volume"]
_CODE_RE = re.compile(r"^[0-9A-Z]{6}$")


class PriceFetchError(RuntimeError):
    """시세를 받지 못했을 때."""


def fdr_fetcher(code: str, start: date, end: date) -> pd.DataFrame:
    """FinanceDataReader 로 [start, end] 일봉을 받는다 (end 포함)."""
    import FinanceDataReader as fdr

    try:
        return fdr.DataReader(code, start.isoformat(), end.isoformat())
    except Exception as exc:  # noqa: BLE001 — 네트워크·파싱 오류를 한 가지로 다룸
        raise PriceFetchError(f"{type(exc).__name__}: {exc}") from exc


def normalize(frame: pd.DataFrame | None) -> pd.DataFrame:
    """종가·거래량만 남기고 날짜 오름차순으로 정리한다. 빈 응답은 빈 표로 돌려준다."""
    if frame is None or frame.empty:
        return pd.DataFrame(columns=_COLUMNS, index=pd.DatetimeIndex([], name="Date"), dtype=float)
    missing = [c for c in _COLUMNS if c not in frame.columns]
    if missing:
        raise PriceFetchError(f"시세 응답에 컬럼이 없습니다: {missing}")
    out = frame[_COLUMNS].copy()
    out.index = pd.DatetimeIndex(pd.to_datetime(out.index)).normalize()
    out.index.name = "Date"
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out.astype(float)


# 시작일 기록이 없는 예전 캐시: 첫 거래일이 필요한 시작일보다 이만큼(달력 일수) 늦어도 덮는 것으로 본다 (주말·연휴)
_OLD_CACHE_SLACK_DAYS = 10


class PriceStore:
    """기준일까지의 시세를 캐시와 함께 돌려준다. 스레드에서 동시에 불러도 된다."""

    def __init__(
        self,
        fetcher: Fetcher,
        as_of: date,
        lookback_days: int,
        cache_dir: Path | None,
        today: date,
        retries: int = 1,
        retry_wait: float = 0.5,
        refresh: bool = False,
    ) -> None:
        self._fetcher = fetcher
        self._refresh = refresh  # True 면 캐시를 읽지 않고 새로 받아 덮어쓴다
        self._as_of = as_of
        self._start = as_of - timedelta(days=lookback_days)
        self._retries = retries
        self._retry_wait = retry_wait
        # 오늘 기준일이면 확정되지 않은 값을 캐시하지 않는다.
        use_cache = cache_dir is not None and as_of < today
        self._dir = cache_dir / "prices" / as_of.isoformat() if use_cache and cache_dir else None

    def get(self, code: str) -> pd.DataFrame:
        if not _CODE_RE.fullmatch(code):
            raise PriceFetchError(f"종목코드 형식이 올바르지 않습니다: {code!r}")
        cached = self._read_cache(code)
        if cached is not None:
            return cached
        frame = self._fetch(code)
        self._write_cache(code, frame)
        return frame

    def _fetch(self, code: str) -> pd.DataFrame:
        last: PriceFetchError | None = None
        for attempt in range(self._retries + 1):
            try:
                return normalize(self._fetcher(code, self._start, self._as_of))
            except PriceFetchError as exc:
                last = exc
                if attempt < self._retries:
                    time.sleep(self._retry_wait)
        assert last is not None
        raise last

    def _read_cache(self, code: str) -> pd.DataFrame | None:
        if self._dir is None or self._refresh:
            return None
        path = self._dir / f"{code}.csv"
        try:
            frame = normalize(pd.read_csv(path, index_col="Date", parse_dates=["Date"]))
        except (OSError, ValueError, KeyError, PriceFetchError):
            return None  # 없거나 손상된 캐시는 다시 받는다
        return frame if self._covers(code, frame) else None

    def _covers(self, code: str, frame: pd.DataFrame) -> bool:
        """캐시가 이번에 필요한 구간을 덮는가. 짧게 받아 둔 캐시를 쓰면 이력이 있는 종목도 판정 불가가 된다 (#93).

        받을 때 쓴 시작일(``<코드>.start``)이 있으면 그것으로 본다: 같거나 더 이르면 덮는다 (상장한 지 얼마 안 된 종목은
        시세가 짧아도 다시 받지 않는다). 기록이 없는 예전 캐시는 첫 날짜가 필요한 시작일 + 여유(주말·휴장)보다 늦으면 덮지 않는다.
        """
        assert self._dir is not None
        try:
            fetched_from = date.fromisoformat((self._dir / f"{code}.start").read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return frame.empty or frame.index[0].date() <= self._start + timedelta(days=_OLD_CACHE_SLACK_DAYS)
        return fetched_from <= self._start

    def _write_cache(self, code: str, frame: pd.DataFrame) -> None:
        if self._dir is None:
            return
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            # 받을 때 쓴 시작일(_covers)은 시세를 바꾸기 전에 지우고 다 쓴 뒤에 적는다. 중간에 실패해도 예전 시작일이 새 시세와
            # 짝지어 남지 않는다 (기록이 없으면 첫 날짜로 판단한다)
            (self._dir / f"{code}.start").unlink(missing_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self._dir, suffix=".tmp")
            os.close(fd)
            frame.to_csv(tmp)
            os.replace(tmp, self._dir / f"{code}.csv")
            (self._dir / f"{code}.start").write_text(self._start.isoformat(), encoding="utf-8")
        except OSError as exc:
            logger.warning("시세 캐시 저장 실패 (%s): %s", code, exc)

"""목록 생성 (이슈 #14): 기준일의 시세만으로 분석 대상 목록을 만든다. 모델도 계정도 쓰지 않는다.

기존 1단계 동작을 세션이 쓰는 모양으로 감싼다.

1. 전종목 목록을 받아 종류(우선주·스팩·관리종목·리츠·신규상장 …)를 표시한다.
2. 설정에서 제외하기로 한 종류와 거래정지 의심 종목을 뺀다. 투자주의환기·외국기업은 빼지 않고 표시만 한다.
3. 시세 필터를 적용한다: 20거래일 평균 거래대금(종가×거래량 근사), 종가 > 20일선, 종가 > 60일선.
   RSI 는 값만 저장하고 조건으로 쓰지 않는다 (설정에 ``rsi_max`` 가 없을 때).
4. 평균 거래대금이 큰 순서로 순번을 매긴다 (1부터).
5. 목록에 남은 종목에만 수급을 조회해 상태와 순매수 합계를 채운다 (#15). **표시만 하고 종목을 거르지 않는다.**
6. 목록에 남은 종목에만 업종 코드·업종명·기업 설명을 조회해 채운다 (#16). 읽지 못한 종목은 빈 칸이다.

시세를 받지 못했거나 이력이 부족한 종목은 목록에 넣지 않는다 (지어내지 않는다).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from krx_screener import universe
from krx_screener.config import Config
from krx_screener.externals import Externals
from krx_screener.flow import STATUS_LABELS, UNCONFIRMED, apply_flow
from krx_screener.prices import PriceStore
from krx_screener.repository import Item
from krx_screener.screen import (
    TREND_KEYS,
    ScreenResult,
    lookback_days,
    map_with_progress,
    run_screen,
)

logger = logging.getLogger(__name__)

Progress = Callable[[str, int, int], None]  # (단계, 한 개수, 전체 개수)


def _no_progress(stage: str, done: int, total: int) -> None:
    pass


_FLOW_CODE_BY_LABEL = {label: code for code, label in STATUS_LABELS.items()}  # 수급 상태: 한국어 표기 → 저장값


def _value(row: Mapping[str, Any], name: str) -> Any:
    """후보 표 한 줄의 값. 칸이 없거나 비어 있으면 None (지어내지 않는다)."""
    value = row.get(name)
    return None if value is None or pd.isna(value) else value


def _whole(row: Mapping[str, Any], name: str) -> int | None:
    value = _value(row, name)
    return None if value is None else int(round(float(value)))


def _flag(row: Mapping[str, Any], name: str) -> bool | None:
    """참·거짓 칸. 비어 있으면 None (판정 불가). ``candidates.csv`` 의 ``True``/``False`` 는 pandas 가 읽으며 참·거짓으로 바꾼다.

    참·거짓 값이 아니면(예: 글자 ``"False"``) 판정 불가로 둔다 — 거짓을 참으로 읽지 않는다.
    """
    value = _value(row, name)
    return bool(value) if isinstance(value, bool | np.bool_) else None


def item_from_row(seq: int, row: Mapping[str, Any], window: int | None) -> Item:
    """후보 표(1단계 결과에 수급 칸을 붙인 것, 또는 그것을 저장한 ``candidates.csv``)의 한 줄을 세션 종목으로.

    웹 목록 뽑기와 명령줄(``run``, ``analyze`` 의 후보 파일 등록)이 같이 쓴다. ``code``·``name`` 만 반드시 있어야 하고,
    없는 칸은 빈 값이다. 순매수 합계는 수급 기간 ``window`` 의 칸(``foreign_net_{window}d``)에서 읽는다.
    기간을 모르면(``None``) 빈 값으로 둔다. 수급 상태는 한국어 표기를 저장값으로 바꾸고, 모르면 ``unconfirmed``.
    """
    rsi = _value(row, "rsi")
    return Item(
        seq=seq,
        code=str(row["code"]),
        name=str(row["name"]),
        market=str(_value(row, "market") or ""),
        close=_whole(row, "close"),
        avg_trading_value=_whole(row, "avg_trading_value_approx"),
        rsi=None if rsi is None else float(rsi),
        flow_status=_FLOW_CODE_BY_LABEL.get(str(_value(row, "flow_status") or ""), UNCONFIRMED),
        foreign_net_5d=_whole(row, f"foreign_net_{window}d") if window else None,
        institution_net_5d=_whole(row, f"institution_net_{window}d") if window else None,
        is_caution=bool(_value(row, "is_caution") or False),
        is_foreign=bool(_value(row, "is_foreign") or False),
        **{key: _flag(row, key) for key in TREND_KEYS},  # 장기 추세 표시 (#93). 칸이 없으면(예전 파일) 판정 불가
    )


def classify_listing(externals: Externals, as_of: date, limit: int | None = None) -> pd.DataFrame:
    """전종목 목록을 받아 종류를 표시한다. ``limit`` 이면 앞에서 N개만 (명령줄 점검용)."""
    classified = universe.classify(externals.listing(), as_of)
    return classified.head(limit).reset_index(drop=True) if limit else classified


def screen(
    classified: pd.DataFrame,
    externals: Externals,
    config: Config,
    as_of: date,
    today: date,
    *,
    workers: int = 8,
    cache_dir: Path | None = None,
    refresh: bool = False,
    retry_wait: float = 0.5,
    progress: Callable[[int, int], None] | None = None,
) -> ScreenResult:
    """제외 규칙과 1단계 시세 필터. ``progress(한 개수, 전체)``."""
    store = PriceStore(
        externals.prices, as_of, lookback_days(config.filters, config.trend), cache_dir, today=today, refresh=refresh, retry_wait=retry_wait
    )
    return run_screen(classified, config, as_of, store, workers=workers, progress=progress)


def attach_flow(
    result: ScreenResult,
    externals: Externals,
    config: Config,
    as_of: date,
    *,
    mode: str,
    workers: int = 8,
    retry_wait: float = 0.5,
    progress: Callable[[int, int], None] | None = None,
) -> list[Item]:
    """후보에 수급을 붙이고(``result.candidates`` 의 칸과 ``result.flow``) 순번 순서의 종목으로 돌려준다.

    **넘겨받은 ``result`` 를 그 자리에서 바꾼다.** ``filter`` 면 후보가 줄어드므로, 1단계 결과로 셀 값(``universe_stats``)은 이것을 부르기 전에 센다.

    읽지 못한 종목은 ``미확인``·빈 합계로 남고 빠지지 않는다. ``mode == "filter"`` 면 "약함"만 뺀다 (명령줄 ``run`` 만 쓴다.
    웹은 늘 ``"mark"`` — 수급은 표시만 한다). ``progress(한 개수, 전체)`` 는 시작할 때 (0, 전체) 로 한 번 불린다.
    """
    window = config.flow.window_days
    if progress:
        progress(0, len(result.candidates))
    result.candidates, result.flow = apply_flow(
        result.candidates, mode, window, as_of, externals.trend, workers, progress, retry_wait=retry_wait
    )
    rows = result.candidates.to_dict("records") if not result.candidates.empty else []
    return [item_from_row(seq, row, window) for seq, row in enumerate(rows, start=1)]


def _read_sector(externals: Externals, code: str):
    """업종 조회는 어떤 이유로든 목록 만들기를 멈추게 하지 않는다 (읽지 못하면 빈 칸)."""
    try:
        return externals.sector(code)
    except Exception:  # noqa: BLE001 — 외부 경계의 예측하지 못한 실패가 세션 생성 전체를 막으면 안 된다
        logger.warning("업종 조회 실패 (%s) — 빈 칸으로 둔다", code, exc_info=True)
        return None


def _apply_sector(items: list[Item], externals: Externals, workers: int, progress: Progress | None = None) -> None:
    """종목마다 업종 코드·업종명·기업 설명을 채운다. 읽지 못한 종목은 세 값 모두 빈 칸이다."""
    report = progress or _no_progress
    report("sector", 0, len(items))
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        infos = map_with_progress(
            pool, lambda it: _read_sector(externals, it.code), items, lambda done, total: report("sector", done, total)
        )
    for item, info in zip(items, infos, strict=True):
        if info is not None:
            item.sector_code = info.code
            item.sector_name = info.name
            item.description = info.description


def universe_stats(result: ScreenResult) -> dict:
    """1단계 결과에서 전종목 수치만 뽑는다 (종목별 내용은 넣지 않는다)."""
    return {
        "listing_total": result.listing_total,
        "after_static": result.after_static,
        "evaluated": result.evaluated,
        "candidates": len(result.candidates),
        "undetermined": len(result.undetermined),
        "zero_volume_excluded": result.zero_volume_excluded,
        "fail_each": dict(result.fail_each),
        "breadth_trend": result.breadth_trend,  # 시장 폭 추이 (#94). 시세를 다 읽는 지금만 셀 수 있다
    }


def build_items(
    externals: Externals,
    config: Config,
    as_of: date,
    today: date,
    *,
    workers: int = 8,
    cache_dir: Path | None = None,
    retry_wait: float = 0.5,
    progress: Progress | None = None,
) -> tuple[list[Item], dict]:
    """기준일의 목록을 순번 순서의 종목들과, 그 목록을 만들며 센 전종목 수치로 돌려준다 (저장은 호출하는 쪽이 한다).

    전종목 수치(``universe_stats``)는 시세를 확인한 종목 수와 조건별 불충족 수 같은 **개수**다. 이 값은 시세를 다 읽는 이 순간에만 알 수 있어서
    세션에 같이 저장하고, 정리 때 종합 평가에 쓴다 (``summary``).

    ``progress(단계, 한 개수, 전체 개수)`` 는 단계(``prices`` → ``flow`` → ``sector``)가 시작될 때와 종목 하나가 끝날 때마다 불린다.
    언제나 이 함수를 부른 스레드에서 불리므로 받는 쪽이 잠금을 걸 필요가 없다.
    """
    report = progress or _no_progress
    report("prices", 0, 0)  # 전체 개수는 제외 규칙을 적용한 뒤에야 안다
    result = screen(
        classify_listing(externals, as_of), externals, config, as_of, today,
        workers=workers, cache_dir=cache_dir, retry_wait=retry_wait, progress=lambda done, total: report("prices", done, total),
    )
    stats = universe_stats(result)  # 수급을 붙이기 전의 1단계 결과로 센다
    items = attach_flow(
        result, externals, config, as_of,
        mode="mark", workers=workers, retry_wait=retry_wait, progress=lambda done, total: report("flow", done, total),
    )
    _apply_sector(items, externals, workers, report)
    return items, stats

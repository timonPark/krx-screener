# 2026-12-18 #94 시장 폭 날짜별 추이

상위 에픽 #95 (평가점수 검증과 보조 표시). 화면은 #97. PR #137 (`risk:medium`).

## 검토 (작업 전)

판정: 적절 (계산 방법·표시 위치를 정한 뒤)

- 선행: 없음 (본문에 `선행:` 없음). #97 이 이 이슈에 막혀 있다.
- 과거 기록: `2026-12-17-125-breadth.md` (시장 폭 계산을 `summary.breadth()` 한 곳으로 모음, API 모양은 #94·#97 에서 정하기로 함), `2026-12-17-93-long-trend.md`·`2026-12-17-134-trend-screen.md` (시세를 약 1년 반 받게 된 배경), `2026-11-08-summary-charts.md` (서버 SVG 차트).
- 되짚기: 지금은 목록을 만들 때 센 전종목 수치(`universe_stats`)로 **그날 하루**의 "N일선 위 비율"만 보인다. 시장 폭이 넓어지는 중인지 좁아지는 중인지 보이도록 날짜별 추이(예: 최근 20거래일)를 더한다. 표시만 하고 후보·처리에는 손대지 않는다.
- 지금 동작 (읽은 것):
  - `listing.build_items` → `screen.run_screen` 이 제외 규칙을 거친 **전종목**의 일봉을 받는다. 받는 기간은 `screen.lookback_days` = 장기 추세(252거래일)까지 덮는 약 1년 반이다 (#93).
  - `screen.evaluate` 는 그 시세에서 기준일 하루의 `above_ma{n}` 만 판정하고, `run_screen` 이 개수(`fail_each`)로 센다. 날짜별 값은 버린다.
  - `universe_stats` 는 `sessions.universe_stats`(jsonb)에 저장되고, 정리 때 `session_summaries.universe_stats` 로 복사된다. `summary.breadth()` 가 이 값으로 문장·보고서 표·SVG 차트를 만든다. 화면(`frontend/src/app.ts`)은 `universe_stats` 로 따로 계산한다.
- 어긋남 / 이슈가 놓친 것:
  - 이슈의 두 안 말고 **세 번째 안**이 있다: 목록을 만들 때 이미 받은 전종목 시세(1년 반)로 최근 20거래일의 "N일선 위 비율"을 함께 세어 `universe_stats` 에 넣는다. 추가 조회 없음.
  - 세션을 모으는 안은 사용자가 목록을 뽑은 날짜만 점으로 남아 띄엄띄엄하고, 세션마다 `price_above_ma` 설정이 다를 수 있다. 날짜마다 다시 계산하는 안은 날짜당 전종목 조회라 조회량이 크다 (이슈에 적힘).
  - 세 번째 안의 한계: 과거 날짜도 **오늘 기준 종목 구성**(제외 규칙·상장 목록)으로 센다. 그날 상장폐지된 종목은 빠진다. 문서와 표시에 밝힌다.
  - 이 기능 전에 만든 세션은 추이가 없다 → 그리지 않는다 (0 으로 채우지 않음).
- 물은 것:
  1. 계산 방법 — 추천 "목록 뽑을 때 함께 세기"(추가 조회 없음, 날짜가 빠짐없이 이어짐) → 사용자: 그대로.
  2. 표시 위치 — 추천 "정리 요약 SVG 차트(`breadth-trend`) 추가 + 보고서 '차트' 절에도"(화면과 보고서가 같은 그림) → 사용자: 그대로. 화면 배치는 #97.
- 구현 방식: `screen.evaluate` 가 이미 받은 종가로 최근 20거래일마다 각 이동평균선 위인지(`Evaluation.ma_days`) 판정하고, `run_screen` 이 판정 대상 종목만 모아 날짜별 (위인 수, 셀 수 있던 수)로 센다(`ScreenResult.breadth_trend`). `listing.universe_stats` 가 그대로 저장한다. 읽기는 `summary.breadth_trend()` 한 곳. 이동평균은 필터와 같은 `sma` 로 계산해 기준일 값이 기존 시장 폭과 같다.
  버린 대안: `rolling().mean()` — 빠르지만 부동소수 합산 순서가 `sma` 와 달라 기준일 값이 기존 시장 폭과 어긋날 수 있다.
- 만들 것: 계산·저장, `summary.breadth_trend()`, SVG 꺾은선 차트와 마크다운 텍스트 표, HTML 보고서 차트 절, 문서(`backend-design.md`·`frontend-spec.md` API 표·`GLOSSARY.md`).
- 만들지 않을 것: 화면(#97), 종합 평가 문장에 추이 넣기(판단 문장 금지), 일수 설정 키(요청 밖, 상수 `BREADTH_TREND_DAYS = 20`), 옛 세션 채워 넣기.
- 완료 기준: 이슈의 완료 조건 7개.
- 확인 수단: `pytest`(테스트 DB 포함), 실제 시세 캐시(2026-12-16)로 1단계를 돌려 추이 값 확인, 차트를 그림으로 바꿔 눈으로 확인.

## 수행한 변경

- `src/krx_screener/screen.py`: `BREADTH_TREND_DAYS = 20`, `ma_days()`(날짜 → {일수: 위인가}, 이력이 모자란 일수는 넣지 않음), `Evaluation.ma_days`, `ScreenResult.breadth_trend`, `_breadth_trend()`(판정 대상만, 그날 없는 종목은 분모에서 뺌, 최근 20일).
- `src/krx_screener/listing.py`: `universe_stats` 에 `breadth_trend`.
- `src/krx_screener/summary.py`: `BreadthDay`, `breadth_trend(stats)` (없으면 None, 오래된 날부터, 짧은 선부터, 분모 0 이면 None).
- `src/krx_screener/summary_charts.py`: `breadth-trend` 차트(꺾은선, 0~100%, 빈 날은 점도 선도 없음), 마크다운 텍스트 표(빈 날은 `-`), `CHART_NAMES` 에 추가.
- `src/krx_screener/summary_report.py`: HTML 보고서 차트 절에 `breadth-trend`.
- `src/krx_screener/routes_sessions.py`: 차트 설명과 404 문구.
- 문서: `docs/backend-design.md`(차트 6개, 시장 폭 추이 절), `docs/frontend-spec.md`(API 표의 차트 이름·404), `GLOSSARY.md`(시장 폭, 시장 폭 추이).
- 테스트: `test_screen.py` 4개, `test_summary.py` 4개(매개변수 포함 7건), `test_summary_charts.py` 5개, `test_summary_charts_api.py` 1개. 바꾼 기존 단언: 차트 이름 목록(`test_the_chart_names_are_the_ones_the_api_serves`), HTML 보고서의 SVG 수 5→6(`test_summary_charts_api.py`, `test_browser_screen.py` — 공용 픽스처 `STATS` 에 추이를 넣어서). 화면 차트 5개 단언은 그대로(#97).

## 설계 결정

- 과거 날짜도 기준일의 종목 구성(제외 규칙·상장 목록)으로 센다. 그 사이 상장폐지된 종목은 없다 → 문서(`backend-design.md`, `GLOSSARY.md`)에 밝힘.
- 추이는 종합 평가 문장에 넣지 않는다 (이슈: 판단·권유 문장 금지). 테스트로 못 박음.
- 404 문구를 "이 목록에는 이 차트를 그릴 전종목 수치(시장 폭 추이는 날짜별 개수)가 저장되어 있지 않습니다." 로 바꿈 — 전종목 수치는 있지만 추이가 없는 옛 세션에도 맞게.

## 검증 결과

이번에 돌린 결과:

- 새 테스트를 먼저 쓰고 실패 확인: `test_screen.py`(3개 FAILED → import 추가 뒤 수집 단계 `ImportError`), `universe_stats` 테스트 1개 FAILED, `test_summary.py` 수집 `ImportError`, `test_summary_charts.py` 5개 FAILED, HTML 보고서 SVG 수 테스트 FAILED(5 ≠ 6).
- 전체 `pytest`(테스트 DB `krx_screener_test`, `docker compose up -d`) **1658 passed**, skipped 없음. `ruff check src tests` 통과. 화면 소스는 바꾸지 않아 `npm run typecheck`·`lint` 대상 아님.
- 실제 데이터: 시세 캐시 2026-12-16 으로 1단계를 돌림 (상장 목록은 FinanceDataReader 에서 실제로 받음, DB 쓰기 없음, 쿼터 없음). 6.1초, 판정 대상 2,360개. 추이 20거래일(2026-11-19 ~ 2026-12-16), 20일선 위 14.5% ~ 80.5%. 기준일 값(20일선 69.6%, 60일선 40.4%)이 기존 시장 폭과 같음을 단언으로 확인. 60일선 분모가 앞쪽 날에 2,357~2,359 로 조금 작다 (그날 60일 이력이 모자란 종목).
- 차트를 PNG 로 바꿔 눈으로 확인: 처음에 범례가 부제와 겹쳐 한 줄 내림 → 다시 그려 겹침 없음 확인.
- 리뷰 반영 뒤 다시: `ruff` 통과, 전체 `pytest`(테스트 DB) **1658 passed**, skipped 없음 (문서·주석만 바뀌어 새 테스트 없음).
- 못 한 것: `serve` 로 실제 개발 DB 의 세션을 새로 뽑아 API 로 차트를 받아 보지 않았다 (셸에 `KRX_SCREENER_DATABASE_URL` 없음). 같은 경로는 API 테스트(테스트 DB)가 확인한다.

## 코드 리뷰

| 리뷰어 | 모델 | 걸린 시간 |
|---|---|---|
| 새 서브에이전트 (대화를 모름, 읽기만) | Claude Opus 5.5 | 약 3분 30초 |

높음 지적 없음. 날짜 범위(기준일 포함 20거래일), 기준일 값 = `evaluated − fail_each`, 분모, 옛 세션, 영숫자 코드 무관, 추가 조회 없음, 판단 문장 없음을 코드로 확인했다는 보고.

| 파일:줄 | 지적 | 판정 | 확인한 것 / 부적합 이유 |
|---|---|---|---|
| `docs/frontend-spec.md:226`, `docs/backend-design.md:133` | 세션 조회 응답의 `universe_stats` 에 `breadth_trend` 가 실리는데 응답 예시가 그대로이고, "API 에 시장 폭 필드를 더할지는 #94·#97 에서 정한다"가 남아 있음 (중) | 적합 — 반영 | 사실 (`MarketSummaryOut.universe_stats: dict` 를 그대로 내보냄). 응답 예시에 `breadth_trend` 줄, 설계 문서 문장 갱신. `docs/api-testing.md` 는 요약 응답을 다루지 않아 바꿀 곳 없음 |
| `screen.py` `_breadth_trend` | 날짜가 전종목 날짜의 합집합이라, 한 종목에만 있는 엉뚱한 날짜가 섞이면 분모 1 인 날이 생김 (낮음) | 부적합 — 코드는 그대로, PR 에 밝힘 | 가정한 데이터 오류이고 실제 캐시(2,360종목)에서는 20일 모두 분모 2,357 이상이었다. 막으려면 "분모가 몇 이상인 날만" 같은 근거 없는 기준을 새로 만들어야 한다 |
| `screen.py`·`summary.py` 주석, `docs/backend-design.md` | 문서는 "그날 거래가 없던 종목은 뺀다"고 쓰지만 코드는 봉이 없는 날만 뺀다 (거래량 0 인 봉은 셈) (낮음) | 적합 — 반영 | 사실. 문구를 "그날 봉(일봉 행)이 없거나"로 바꿈. 동작은 그대로 |
| `summary_charts.py` 범례 | 이동평균이 5개 이상이면 범례가 폭을 넘음 (낮음) | 부적합 (범위 밖) | 설정 기본값 `[20, 60]` 이고 이동평균을 늘리는 요청은 없다 |

## 회고

1. 정보: 상태 질문에 표와 결정 사항을 늘어놓아 "핵심만", "왜 복잡하게"라는 지적을 받았다.
   - 겪은 일: "진행상황"을 묻자 에픽 표·결정할 것·핸드오프를 다 적었고, 사용자가 원한 답은 "브랜치만 체크아웃했고 아무것도 안 했다" 한 줄이었다.
   - 고칠 곳: 에이전트 기억(상태 질문엔 한두 문장으로 먼저)에 남김. 문서 변경 제안은 없음.
   - 이미 막는가: 아니다. `CLAUDE.md`·`docs/workflow.md` 에 답의 길이 규칙은 없다.
   - 환경 탓인가: 아니다. 에이전트의 판단 문제.
   - 되풀이되는가: 그렇다 — 진행상황 질문은 자주 온다. `work_history/mistakes.md` 10 에 덧붙임 (같은 작업의 `git stash` 비교는 11).

## 다음 작업 핸드오프

- #97 (화면): 정리 요약 차트 목록(`frontend/src/app.ts` `MARKET_CHARTS`, `types.ts` `ChartName`)에 `breadth-trend` 를 더하고, 추이를 저장하지 않은 목록이면 그리지 않는다 (`universe_stats.breadth_trend` 가 없으면 404). `test_browser_screen.py` 의 화면 차트 5개 단언도 함께 바뀐다.
- 에픽 #95: #97 이 마지막 하위 이슈라 머지 승인 전에 구조 점검을 돌린다.

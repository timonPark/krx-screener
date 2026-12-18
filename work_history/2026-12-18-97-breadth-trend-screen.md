# 2026-12-18 #97 화면: 시장 폭 날짜별 추이

상위 에픽 #95 (평가점수 검증과 보조 표시). 에픽의 마지막 하위 이슈 → 머지 승인 전에 구조 점검. PR #140 (`risk:low`).

## 검토 (작업 전)

판정: 적절

- 선행: #94 닫힘 (PR #137).
- 과거 기록: `2026-12-18-94-breadth-trend.md` (계산·저장·서버 SVG 차트 `breadth-trend`, 핸드오프: `MARKET_CHARTS`·`ChartName` 에 더하고, 추이가 없는 목록이면 그리지 않는다, 브라우저 테스트의 화면 차트 5개 단언이 바뀐다). `2026-12-17-134-trend-screen.md` (화면 작업 절차).
- 되짚기: 정리 요약 카드의 차트 줄(종합 평가 아래)에 #94 의 서버 SVG `breadth-trend` 를 "전종목 시장 폭" 다음에 `<img>` 로 보인다. 화면과 HTML 보고서가 같은 그림이다. 추이를 저장하지 않은 목록(#94 이전)은 그 그림을 빼고, 깨진 그림이나 0 으로 채운 그림을 보이지 않는다.
  화면을 쓰는 순서: 목록을 정리하면 카드에 차트가 나타난다 → 시장 폭 막대 옆에 추이 꺾은선이 보인다 → 누르면 새 탭에서 크게 열린다 → 조회가 돌아도 같은 정리면 그림을 다시 받지 않는다 (기존 동작 그대로).
- 어긋남: 없음. 위치·그리는 쪽은 #94 에서 사용자가 정했다 (정리 요약의 서버 SVG). 값이 없는 날은 서버 차트가 점·선을 그리지 않는다 (#94 테스트).
- 물은 것: 없음.
- 구현 방식: `types.ts` `ChartName` 에 `'breadth-trend'`, `app.ts` `MARKET_CHARTS` 에 `['breadth-trend', '전종목 시장 폭 추이']`, `chartsHtml` 의 거르기를 차트마다(시장 폭은 `evaluated`, 추이는 `breadth_trend` 배열이 비어 있지 않을 때)로. 버린 대안: 화면에서 직접 그리기 — #94 결정(서버 SVG 하나로 화면·보고서 일치)과 어긋난다.
- 만들 것: 위 두 파일, 브라우저 테스트 단언, `docs/frontend-spec.md` 4.4' 차트 줄.
- 만들지 않을 것: 서버 차트·API (#94 에서 끝남), 판단 문장.
- 완료 기준: 이슈 완료 조건 4개.
- 확인 수단: 브라우저 테스트(`tests/test_browser_screen.py`, 실제 서버 + 가짜 외부), `npm run typecheck`·`npm run lint`, 추이가 없는 세션에서 그림이 빠지는지 테스트.

## 수행한 변경

- `frontend/src/types.ts`: `ChartName` 에 `'breadth-trend'`.
- `frontend/src/app.ts`: `MARKET_CHARTS` 에 `['breadth-trend', '전종목 시장 폭 추이']`(시장 폭 다음). `chartsHtml` 의 거르기를 차트별 표(`drawable: Partial<Record<ChartName, boolean>>`)로 — 시장 폭은 `evaluated` 가 있을 때, 추이는 `universe_stats.breadth_trend` 가 비어 있지 않은 배열일 때만 그림을 부른다 (서버가 404 를 주는 조건과 같다).
- `tests/test_browser_screen.py`: 정리 후 화면 차트 단언을 6개로(추이 포함, `loaded` 도 확인). 새 테스트 `test_a_list_saved_before_the_breadth_trend_shows_no_trend_chart` — 추이 없는 목록을 넣고 정리한 뒤 화면 차트가 5개이고 모두 그려졌는지.
- `tests/browser/scenarios.ts`: `seededCharts` 시나리오 (정리 요약 카드의 차트 alt·그려졌는지).
- `docs/frontend-spec.md` 4.4' 차트 줄과 API 표, `docs/backend-design.md` 시장 폭 문장 한 줄.

## 설계 결정

- 없음 (위치·그리는 쪽은 #94 결정 그대로).

## 검증 결과

이번에 돌린 결과:

- 테스트 먼저: 화면 차트 6개 단언 FAILED(추이 없음). 새 "추이 없는 목록" 테스트는 구현 전에는 당연히 통과(추이를 안 그리므로) → 거르기 없이 `MARKET_CHARTS` 만 더한 판에서 **FAILED**(alt 6개) 확인 → 거르기를 더해 통과.
- `npm run typecheck`·`npm run lint` 통과 (처음엔 새 시나리오의 안 쓰는 인자 `ui` 로 TS6133 → `_ui`).
- 브라우저 테스트 9 passed. 전체 `pytest`(테스트 DB) 1683 passed, skipped 없음. `ruff` 통과.
- 리뷰 반영(타입) 뒤: `typecheck`·`lint` 통과. 키를 `'breadth-trnd'` 로 잘못 쓴 판을 저장소 밖 복사본으로 만들어 돌려 TS2353 로 실패하는 것을 보고, 복사본으로 되돌려 `cmp` 같음 확인.
- 못 한 것: 실제 개발 DB 세션을 `serve` 로 열어 눈으로 보지는 않았다 (셸에 `KRX_SCREENER_DATABASE_URL` 없음). 같은 화면을 실제 서버 + 테스트 DB 의 브라우저 테스트가 본다 (그림이 실제로 받아져 그려졌는지 `naturalWidth` 로 확인).

## 코드 리뷰

| 리뷰어 | 모델 | 걸린 시간 |
|---|---|---|
| 새 서브에이전트 (대화를 모름, 읽기만) | Claude Opus 5.5 | 약 2분 10초 |

높음·중간 지적 없음. 거르기 조건이 서버의 404 조건(`summary.breadth_trend()` 가 None)과 같다는 것, null·키 없음·빈 배열 세 경우 모두 부르지 않는다는 것을 코드로 확인했다는 보고.

| 파일:줄 | 지적 | 판정 | 확인한 것 / 부적합 이유 |
|---|---|---|---|
| `frontend/src/app.ts` `drawable` | `Record<string, boolean>` 이라 키 오타를 타입이 못 잡음 (낮음) | 적합 — 반영 | `Partial<Record<ChartName, boolean>>` 로. 오타 판에서 TS2353 실패 확인 (위) |
| 작업 기록 | 검토 절만 있음 (낮음, 절차) | 적합 — 반영 | 리뷰 시점엔 작업 중이었다. 이 절들과 구조 점검을 채움 |
| `tests/test_browser_screen.py` | 다른 테스트 파일의 `ROWS, STATS, make` 를 가져와 그 파일이 바뀌면 전제가 조용히 바뀔 수 있음 (낮음) | 부적합 | 같은 픽스처를 쓰는 것이 API 테스트와 화면 테스트가 같은 값을 보게 하는 장치다. 전제(시장 폭 있음)가 깨지면 단언이 바로 실패한다 |

## 구조 점검 2026-12-18 (에픽 #95)

새 서브에이전트(대화를 모름, 읽기만)가 `docs/workflow.md` "구조 점검" 대로 돌렸다. 근거 줄 가운데 `summary.py:150`, `app.ts:438`·`473`, `cli.py:349`, 커밋 39ea160 은 직접 다시 확인했다.

살펴본 범위: `docs/backend-design.md` 전부. `src/` 에서 이번 범위에 바뀐 모듈(`summary.py`·`summary_charts.py`·`summary_report.py`·`screen.py`·`listing.py`·`processing.py`)은 끝까지, `analysis_queue.py`·`repository.py`·`cli.py`·`routes_sessions.py`·`config.py`·`universe.py` 는 관련 부분. `frontend/src/` 는 `app.ts`·`criteria.ts`·`trend.ts`·`api.ts`·`config.ts`·`report.ts` 끝까지, `types.ts`·`mock.ts` 관련 부분. `tests/` 는 준비 함수와 파일끼리의 import 위주 (모든 본문을 끝까지 읽지는 않음). 커밋하지 않은 #97 변경 포함. git log: 지난 점검(e24b45c, 2026-12-17) 이후 HEAD(a0a29a8)까지 `src frontend/src tests` 16커밋 (#125·#126·#127·#131·#93·#134·#94·#138). 열린 이슈 #132·#97·#95.
2026-12-16 보고서 후보 중 처리된 것(1번 서버 쪽 #125, 2·4번 #126, 3번 #127, 대기열 메서드 #131)은 다시 올리지 않았다.

### 1. 종목 목록 칸의 목록이 명령줄 대기열 쪽에 한 벌 더 있다 — 강함

- 지금: 세션 종목 칸(시장·종가·평균 거래대금·RSI·수급·순매수·표시 둘·장기 추세 넷)을 세 파일이 따로 안다 — `repository.Item`(`repository.py:66-102`)·`_LISTED`(`:106-111`), `analysis_queue.QueueEntry`(`analysis_queue.py:51-72`)와 `enqueue` 의 UPDATE·INSERT 문(`:183-207`), 한 칸씩 옮겨 적는 `cli._entries`(`cli.py:349-370`). 수급 상태는 `cli.py:354` 에서 한국어로 바꾸고 `analysis_queue.py:182` 에서 되돌리며, 역사전도 두 벌(`analysis_queue.py:46`, `listing.py:51`).
- 바뀐 뒤: `AnalysisQueue.enqueue(as_of, items: Sequence[Item])` 가 세션 종목을 그대로 받고 칸 목록은 `repository` 것 하나를 쓴다. 대기열은 자기 규칙(빈 값은 이전 값 유지, 분석 상태 불변, 빠진 끝난 종목 보관)만 안다.
- 근거: 기준 1(세 파일), 기준 2(`QueueEntry`·`cli._entries` 는 옮겨 적기만 함 — 삭제 시험에서 사라짐), 기준 3(#93 이 칸 넷을 더하려고 네 파일을 고쳤고, 대기열 UPDATE 만 빠뜨린 버그를 39ea160 이 따로 고침. #126 핸드오프도 같은 목록을 적어 둠).
- 얻는 것: 칸을 더할 때 고칠 곳 4~5곳 → 1~2곳, "한쪽 쓰기 경로만 빠뜨림"이 생길 자리가 없어짐.
- 비용과 위험: `analysis_queue.py`·`cli.py`(·`repository.py` 칸 목록 공개), `tests/test_analysis_queue.py` 의 `QueueEntry(...)` 준비 12곳. **사용자 DB 를 쓰는 경로** — 빈 값 유지(장기 추세 포함), 명령줄은 업종을 조회하지 않으니 `sector_*` 를 덮지 않기, `rank`=`seq` 를 테스트로 먼저 못 박아야 한다. 쿼터·외부 호출 없음.

### 2. 화면이 전종목 수치(`universe_stats`)를 원자료로 다시 해석한다 — 살펴볼 만함

- 지금: 서버는 시장 폭 계산(`summary.breadth()` `summary.py:145-157`, `breadth_trend()` `:168-183`)과 "그릴 수 있는가"(`summary_charts.render` 가 None → 404, `routes_sessions.py:402-404`)를 한 곳에 둔다. 화면은 `marketStats`(`app.ts:436-447`)가 `fail_each.above_maN` 을 다시 풀고, `chartsHtml`(`app.ts:473-476`, #97 이 추이 규칙 한 줄 더함)이 그릴 차트를 따로 정한다. 차트 묶음·순서도 HTML 보고서(`summary_report.py:339`·`346`)와 화면(`app.ts:467-470`)에 따로.
  **이미 어긋난 곳 (#97 이전부터)**: 서버는 `evaluated` 가 0 이면 시장 폭 없음(`summary.py:150`), 화면 `chartsHtml` 은 `asNumber(evaluated) != null` 이라 0 도 그려 404 `<img>` 를 건다(`app.ts:473`). 시세를 하나도 확인하지 못한 목록에서만 드러난다 (코드로 확인, 실행 안 함).
- 바뀐 뒤: 세션 조회의 `summary` 가 서버가 계산한 시장 폭과 그릴 수 있는 차트 이름 목록을 내려 주고, 화면은 그 목록대로 `<img>` 를 건다. 화면은 `universe_stats` 키를 몰라도 된다.
- 근거: 기준 1(계산과 그리기 조건이 각각 두 곳, 이미 한 번 어긋남). 지난 보고서 1번의 남은 절반 (#125 가 화면 쪽을 #94·#97 로 미뤘는데 #97 은 화면에 규칙을 하나 더함). 같은 모양을 또 쓸 열린 이슈는 없음.
- 얻는 것: 차트를 더하거나 조건을 바꿀 때 화면을 고치지 않음, 0 어긋남이 사라짐.
- 비용과 위험: **API 응답 필드를 더하는 일 — 모양을 먼저 물어야 한다.** `routes_sessions.py`(`SummaryOut`)·`types.ts`·`app.ts`·`mock.ts`, 테스트 `test_frontend_types.py`·`test_session_summary_api.py`·브라우저. 쿼터·DB 쓰기 없음.

### 3. 후보 조건 문구·제외 종류 이름이 화면과 보고서에 따로 — 살펴볼 만함 (지난 5번, 변화 없음)

- 지금: `criteria.ts:5-35` ↔ `summary_report.py:137-169`, 제외 종류 이름은 `criteria.ts:5-8`·`summary_report.py:137-140`·`cli.py:64-72`·`universe.py:39-49`. 장기 추세 이름표는 화면(`trend.ts`)에만 있다 (보고서는 싣지 않기로 #93 사용자 결정) — 지난번보다 늘지 않음.
- 비용과 위험: #57 결정("문구는 화면이 만든다", `backend-design.md:222`)이나 API 에 닿는다. 계약 테스트가 두 쪽을 대조한다.

### 4. KRX 종목코드 형식 검사가 외부 연결 세 곳에 — 살펴볼 만함 (지난 6번, 변화 없음, 얻는 것 작음)

- `^[0-9A-Z]{6}$` 가 `flow.py:28`·`prices.py:29`·`sector.py:30`. 모아도 줄어드는 것은 한 줄 정규식뿐.

#### 뺀 것

- 차트 이름 목록을 함께 고친 것(#94 서버·보고서, #97 화면): 세로로 자른 이슈라 기준 3으로 세지 않음. 같은 지식이 두 곳인 부분은 2번에.
- `universe_stats["breadth_trend"]` 를 `screen._breadth_trend` 가 쓰고 `summary.breadth_trend` 가 읽는 것: 만드는 쪽 하나·읽는 쪽 하나라 중복 아님.
- 테스트가 다른 테스트 파일의 준비 함수를 가져오는 것(`test_process_api` 의 것을 7개 파일, `test_organize_summary_api` 의 `make`·`STATS` 를 5개 파일): 준비가 한 곳에 있고 되풀이되지 않음. 자리 문제는 코드 리뷰의 몫.
- `Item.foreign_net_5d` 이름이 `window_days` 와 따로 노는 것: 이름 문제.
- 예시 모드(`mock.ts`)가 원자료를 흉내 내는 것: 문서가 정한 두 번째 구현. 2번을 하면 함께 바뀜.
- 문서가 낡은 곳 (알림만): `backend-design.md:45` "화면 표시와 보고서는 아직 없다"(#134 가 화면 표시를 더함), `:208` "스키마 v4"(#93 기록상 v6), `:238` "화면의 필터 문구는 고정 글자"(#57 이후 세션 조건으로 만듦).

#### 추천

- 할 것:
  1. **1번부터** — 칸을 더할 때마다 세 파일을 고쳐야 하고 이미 한쪽만 빠뜨린 버그(39ea160)가 났다. API·화면 계약은 그대로이고 명령줄 대기열 안쪽만 바뀐다. 사용자 DB 쓰기 경로라 지킬 규칙 셋을 테스트로 먼저 못 박고 `refactor` 로.
  2. **다음 2번, 모양 정하기에서 API 필드부터 묻는다** — 지난번 받아들여 #125 로 반만 한 일의 나머지이고, 이미 한 번 어긋났다(0 개).
- 하지 않을 것:
  - 3번: #57 결정을 뒤집거나 API 를 바꿔야 하고, 계약 테스트가 두 쪽을 대조하며, 늘어날 일이 보이지 않는다.
  - 4번: 한 줄 정규식이라 줄어드는 지식이 거의 없다.

## 회고

제안: 없음.

올리지 않는 것:
- 새 브라우저 테스트의 `organize` 호출이 `server.url` 끝의 `/` 를 겹쳐 405 가 났다: 한 번 고쳐 다시 돌렸고, 다른 브라우저 테스트는 HTTP 를 직접 부르지 않아 되풀이될 근거가 없다 (되풀이되는가: 아니다).
- 새 시나리오의 안 쓰는 인자로 `typecheck` 가 실패했다: 자동 검사가 바로 잡았다 (이미 막는가: 그렇다).

## 다음 작업 핸드오프

- 에픽 #95 의 하위 이슈가 모두 끝난다 (이 PR 머지 시). 에픽을 닫을지는 사용자 확인 뒤.
- 구조 점검 추천: 1번(대기열 칸 목록 한 벌로, `refactor`), 2번(화면이 원자료를 다시 해석, API 필드부터 묻기). 받아들이면 모양을 정해 이슈 등록. 등록한 `refactor` 이슈는 다음 에픽의 이슈보다 먼저 추천한다.
- 화면 `chartsHtml` 의 `evaluated` 0 어긋남은 2번에 포함 (#97 이전부터 있던 것, 이번 범위 밖).
- 그 밖에 남은 것: #132(bug), #94 회고의 "테스트 DB 켜는 법" 제안(받아들일지 미정).

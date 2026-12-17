# 2026-12-17 #126 명령줄도 Externals 를 거치고 목록 뽑기를 한 벌로

상위 에픽 #124 (구조 점검 후속 정리). PR #129 (`risk:medium`).

## 검토 (작업 전)

판정: 적절

- 선행: 없음 (열린 #93 전에 끝내기를 권함).
- 과거 기록: `2026-12-16-114-structure-review.md` 후보 2·4 (근거 `파일:줄`), `2026-12-17-125-breadth.md` (같은 에픽, `refactor` 절차와 테스트 DB 켜는 법). 이번에 바탕으로 삼은 것: 테스트 DB 를 먼저 켜고 건너뛴 테스트 없이 돌린다.
- 되짚기: 명령줄 `run` 과 웹 목록 뽑기가 같은 단계(분류 → 시세 → 1단계 → 수급)를 따로 갖고, 수급 붙이기·저장 줄 변환도 두 벌이라 이미 어긋났다(`flow.window_days` 가 5 가 아니면 명령줄 대기열 순매수 합계가 빈 값). 명령줄은 외부 경계를 직접 불러 테스트가 `cli` 안쪽을 바꿔 끼운다. 출력은 바꾸지 않고 한 벌로 모은다. 화면 변화 없음.
- 어긋남: 등록 뒤 새 눈 점검이 찾은 두 곳을 시작할 때 물었다 (아래).
- 물은 것 (하나씩, 추천 먼저):
  1. 명령줄의 오늘 날짜를 테스트에서 고정하는 법 — 추천: 웹의 `Dependencies.today` 처럼 `Externals` 밖에서 따로 → **사용자: 추천대로**.
  2. `analyze` 가 `candidates.csv` 로 등록할 때 순매수 합계 — 추천: 고치되 기간은 같은 폴더 `run.json` 의 수급 기간 → **사용자: 추천대로**. 이때 "`run.json` 이 없으면 **지금처럼** 빈 값"이라고 설명했는데 **틀린 설명**이었다: 지금 코드는 `run.json` 과 상관없이 `foreign_net_5d` 칸을 읽는다. 기존 테스트(`test_queue_commands.py`)가 실패해서 알았다. "지금처럼"을 지키도록 `run.json` 에 기간이 없으면 예전처럼 `foreign_net_5d` 칸을 읽게 했다 (PR 과 대화에서 알림).
- 구현 방식: `CliDeps(externals, today)` 를 명령의 `ctx.obj` 로 받는다 (없으면 실제: `server.real_externals`, 한국 시각 오늘). 목록 뽑기는 `listing.classify_listing` → `screen` → `attach_flow` 세 함수로 나눠 웹 `build_items` 와 명령줄 `run` 이 같이 부른다 (명령줄은 진행 막대 두 개를 그대로 둔다). 후보 한 줄 → 종목은 `listing.item_from_row` 하나 (웹 표, 명령줄 표, `candidates.csv`). 버린 대안: 테스트 쪽 주입을 모듈 전역(`cli.set_deps`)으로 — 바꿔 끼우기와 다를 바 없다.
- 만들 것 / 만들지 않을 것 / 완료 기준: 이슈 그대로.
- 확인 수단: `pytest`(테스트 DB), `grep -rn "setattr(cli" tests/`, 실제 `run` 을 `main` 과 이 브랜치로 같은 기준일·같은 캐시 복사본으로 돌려 비교 (대기열 등록은 개발 DB 주소 없이 돌려 건너뜀 — 사용자 DB 를 바꾸지 않음).

## 수행한 변경

- `src/krx_screener/server.py`: `real_externals(config, env)` — 실제 외부 경계를 만드는 한 곳. `build_dependencies` 가 이것을 쓴다. 설정이 없으면(`universe`) 분석 서버 주소는 빈 문자열.
- `src/krx_screener/cli.py`
  - `CliDeps(externals, today)` 와 `_deps(ctx)`. `universe`·`run`·`analyze`·`outcomes` 가 `ctx: typer.Context` 로 받아 외부 경계와 오늘 날짜를 여기서만 얻는다 (`fdr_fetcher`·`naver_trend`·`fetch_listing`·`AnalysisClient`·`default_state_log_root` 직접 호출 없음).
  - `run`: `listing.classify_listing` → `listing.screen` → `listing.attach_flow(mode=config.flow.mode)` 를 부르고, 돌려받은 종목으로 대기열에 넣는다.
  - `_candidate_entries`·`_cell` 을 지우고 `_entries(items)`(종목 → 대기열 항목, 칸 옮기기만)와 `_flow_window(out_dir)`(`run.json` 의 수급 기간, 없으면 5)를 둠. `analyze` 는 `candidates.csv` 를 `listing.item_from_row` 로 읽는다.
- `src/krx_screener/listing.py`: `item_from_row`(없는 칸은 빈 값, 수급 표기 → 저장값, 순매수 합계는 `foreign_net_{window}d`), `classify_listing`, `screen`, `attach_flow`. `build_items` 는 이 셋을 부른다. `_to_item`·`_apply_flow` 삭제.
- `src/krx_screener/flow.py`: `apply_flow` 의 진행을 끝난 순서로 센다 (`screen.map_with_progress`, 웹의 `_apply_flow` 가 쓰던 방식. 결과 순서는 같음).
- 테스트: `test_results_and_cli.py`·`test_analyze_command.py`·`test_outcomes_command.py` 의 픽스처가 `cli`·`uni` 를 몽키패치하지 않고 `tests/fakes.py` 의 `make_externals` 로 만든 가짜를 `CliDeps` 에 담아 `invoke(..., obj=...)` 로 넘긴다. 새 테스트 2개: 수급 기간 3일일 때 `run` 이 넣는 순매수 합계, `run.json`(3일) 이 있는 후보 파일로 `analyze` 가 등록할 때의 순매수 합계.
- `docs/api-testing.md` "명령줄과 화면", `docs/backend-design.md` 명령줄 대기열 아래 한 줄.

## 설계 결정

- 오늘 날짜는 `Externals` 밖 (`CliDeps.today`) — 사용자 결정.
- 후보 파일 등록의 수급 기간은 `run.json`, 적혀 있지 않으면 예전처럼 5 — 사용자 결정 + 위 "틀린 설명" 바로잡기.
- `flow.mode: filter` 는 명령줄 `run` 만, 명령줄은 업종 조회 안 함 — 에픽 #124 "정한 것"(구현 쪽, 출력 유지).
- `apply_flow` 의 진행을 끝난 순서로 바꿨다 — 웹이 쓰던 방식으로 맞춘 것. 명령줄의 진행 막대가 앞 종목 하나가 느려도 늘어난다 (결과·파일·문구는 같음).
- `universe` 의 `real_externals(None)` 은 분석 서버 주소를 빈 문자열로 둔다 — `universe` 는 분석 서버를 부르지 않는다.

## 검증 결과

이번에 돌린 결과:

- **시작 전 테스트를 이 브랜치에서 따로 돌리지 않았다** (`refactor` 절차의 첫 단계를 빠뜨림, 코드 리뷰 지적 1). 기록에 따르면 바로 전 #125 브랜치(지금 `main` 과 같은 코드)에서 2026-12-17 전체 1602 passed (`2026-12-17-125-breadth.md`). 리뷰 뒤 대신 `main`(9435bd0)을 임시 작업 트리로 받아 테스트 DB 로 전체를 돌림: **1539 passed, 63 skipped** — 건너뛴 63개는 임시 작업 트리에 `npm ci` 를 하지 않아 화면 빌드가 안 되는 테스트다 (통과로 치지 않는다). 처음 두 번은 명령 조합이 잘못돼 "no tests ran" 이었다 (원인은 끝까지 확인하지 않음).
- `CliDeps` 주입과 테스트 픽스처를 바꾼 뒤: 명령줄·서버 테스트 99 passed. `grep -rn "setattr(cli" tests/` → 0줄 (`setattr(uni` 도 0줄).
- 새 테스트 2개를 먼저 쓰고 실패 확인: 둘 다 순매수 합계가 `(None, None)`.
- 목록 뽑기를 합친 뒤 전체 `pytest`: 1 failed (`test_queue_commands.py::test_the_queue_is_a_cli_session_with_the_candidate_values_the_screen_can_show` — `run.json` 없는 후보 파일의 `foreign_net_5d` 가 빈 값). 위 "틀린 설명"을 바로잡아 `run.json` 에 기간이 없으면 5 로 읽게 한 뒤 **1604 passed, skipped 없음**.
- 기존 테스트의 단언은 바꾸지 않았다 (`git diff main -- tests/` 의 지운 줄은 몽키패치 줄과 `invoke` 를 부르는 줄뿐).
- `.venv/bin/ruff check src tests` 통과. 화면 소스는 바꾸지 않음.
- 실제로 확인하기 (외부 의존성 "전종목 목록·시세·수급" 행): `main`(임시 작업 트리)과 이 브랜치로 `run --date 2026-11-27` 을 같은 설정·같은 시세 캐시 복사본(2430개)으로 돌림. 개발 DB 주소 없이 돌려 둘 다 대기열 등록 단계에서 안내를 내고 멈춤 (의도 — 사용자 DB 를 바꾸지 않음).
  - `candidates.csv`: `cmp` 같음 (후보 219개).
  - `run.json`: `generated_at` 만 다름. 수급은 `mark`·5일·전부 미확인 (기준일이 10거래일보다 과거라 정상).
  - 명령줄 출력: 결과 폴더 경로 한 줄만 다름.
- 못 한 것: 대기열 등록까지 실제 DB 로 돌리지 않았다 (사용자 DB 변경이라 묻지 않고 하지 않음. 테스트 DB 로는 확인). 수급이 읽히는 기준일(최근 10거래일)로는 돌리지 않았다 (캐시가 없어 전종목 시세를 새로 받아야 함).

## 코드 리뷰

| 리뷰어 | 모델 | 걸린 시간 |
|---|---|---|
| 새 서브에이전트 (대화를 모름, 읽기만) | Claude Opus 5.5 | 약 2분 34초 |

높음·중간 없음. 쿼터 경로(`--dry-run` → 잠금 → 확인 → 건강 확인 → 보내기 순서), 기존 등급 유지, 빈 값, 종목코드, 웹 목록 뽑기 결과·진행 보고·전종목 수치, `filter` 가 웹에 새지 않음(기존 `test_weak_stocks_are_not_removed_even_if_the_config_says_filter`), 후보 0개를 코드로 확인했다는 보고.

| 파일:줄 | 지적 | 판정 | 확인한 것 / 부적합 이유 |
|---|---|---|---|
| 이 기록 "검증 결과" | 완료 조건 1(시작 전 테스트) 미충족 | 적합 — 되돌릴 수 없어 대신 `main` 기준선을 돌리고 PR "못 한 것"에 적음 | 위 "검증 결과" 첫 줄 |
| `tests/test_analyze_command.py:71-76` 등 | `make_externals` 로 감쌌지만 안의 가짜는 파일마다 따로 (`FakeClient`, `fetch`/`naver`, `FakeFetch`) — 완료 조건 2 를 글자 그대로는 못 채움 | 적합 — PR 에 밝힘, 코드는 그대로 | 공통 가짜(`FakeAnalysisServer` 등)로 바꾸면 기존 테스트의 준비·단언(`srv.started` 등)을 고쳐야 해 `refactor` 의 "단언 불변"과 충돌. #127 이 명령줄 `analyze` 를 `FakeAnalysisServer` 로 검증할 때 바꾼다 (핸드오프) |
| `src/krx_screener/cli.py:118-129` | `universe` 를 부르는 테스트 없음 (`externals(None)` 의 유일한 경로) | 적합 — 반영 | `test_universe_command_counts_kinds_from_the_listing_it_is_given`. `universe` 의 목록을 `.head(0)` 으로 깨면 FAILED, 되돌린 뒤 `cmp` 같음 |
| `src/krx_screener/cli.py:369-379` | `_flow_window` 의 두 경우(기간과 칸 불일치, 깨진 `run.json`) 테스트 없음. `true` 를 1 로 받음 | 적합 — 반영 | `test_net_buying_stays_empty_when_the_runs_flow_window_has_no_matching_column` (`item_from_row` 가 없는 칸 대신 5일 칸을 읽게 깨면 FAILED), `test_a_broken_run_json_falls_back_to_the_old_five_day_columns` (깨진 JSON 에서 `None` 을 돌려주게 깨면 FAILED). 되돌린 뒤 `cmp` 같음. `bool` 은 기간으로 받지 않게 함 |
| `src/krx_screener/listing.py:58-80`, `cli._entries` | #93 이 열을 붙이면 `item_from_row`·`Item`·`QueueEntry`·`_entries`·`enqueue` SQL 다섯 곳 | 적합 — 핸드오프에 적음 | 이 이슈 완료 조건(칸 옮기기만)에는 어긋나지 않음 |
| `src/krx_screener/listing.py:108-127` | `attach_flow` 가 받은 `result` 를 바꾼다는 주의가 짧음 | 적합 — 반영 | 독스트링에 "넘겨받은 `result` 를 그 자리에서 바꾼다 … `universe_stats` 는 부르기 전에 센다" |

반영한 뒤 다시 돌림: `ruff` 통과, 전체 `pytest`(테스트 DB) **1607 passed**, skipped 없음.

## 회고

없음 — 테스트 DB 켜는 법은 #125 회고 1 에 이미 제안했다.

올리지 않는 것:
- 시작 전 테스트를 빠뜨림: 질문 2 — `docs/workflow.md` "브랜치 종류별 절차" `refactor` 에 적혀 있다. 내 실수라 실수 문제집에 쌓는다 (6).
- 결정을 물으며 "지금처럼 빈 값"이라고 사실과 다르게 설명함: 질문 2 — 묻기 전에 코드를 확인했으면 생기지 않았다. 실수 문제집 7.

## 다음 작업 핸드오프

- 에픽 #124 다음: #127 (한 종목 처리 순서). 시작할 때 본문의 "결정할 것" 2개(끝난 분석을 찾을 종목 상태와 웹 경로, `--redo` 에서 찾지 않는 대상)를 추천과 함께 묻는다. 이번에 만든 `CliDeps` 로 명령줄 `analyze` 를 `tests/fakes.py` 의 가짜 분석 서버로 검증할 수 있다.
- #126 본문 "결정할 것"의 "`run.json` 이 없으면 지금처럼 빈 값"은 틀린 설명이었다 (위). 이슈에 댓글로 남겼다.
- #127: 명령줄 `analyze` 테스트의 가짜 분석 서버를 `tests/fakes.py` 의 `FakeAnalysisServer` 로 바꿀 때 `tests/test_analyze_command.py` 의 `server` 픽스처(`analysis=FakeClient(...)`)를 고친다. `CliDeps.externals` 의 모양은 그대로 쓴다.
- #93: 표시 열을 붙이면 `listing.item_from_row`·`repository.Item`·`analysis_queue.QueueEntry`·`cli._entries`·`AnalysisQueue.enqueue` 의 SQL 을 함께 고친다 (코드 리뷰 지적).

# 2026-12-18 #132 걸린 시간을 재지 않은 분석의 analysis.csv 빈 칸

단독 이슈 (에픽 없음). PR #143 (`risk:low`).

## 검토 (작업 전)

판정: 적절

(이 절은 구현 뒤에 적었다 — 절차는 구현 전에 적게 되어 있다. 아래 "회고" 참고. 검토 내용 자체는 구현 전에 이슈와 코드를 읽으며 한 것이다.)

- 선행: 없음.
- 과거 기록: `2026-12-17-127-process-one.md` (코드 리뷰에서 이 문제가 지적됨, PR #130), #126 기록(`run.json`·명령줄 `Externals`).
- 되짚기: DB 에 걸린 시간이 없는(NULL) 줄 — 서버의 끝난 분석을 가져온 종목, 시간 없이 가져온 옛 결과, 실패, 건너뜀 — 이 `analysis.csv` 의 `elapsed_seconds` 에 `0.0` 으로 나온다. 빈 칸으로 쓰고, 다시 읽을 때 빈 칸·옛 `0`·`0.0` 은 모름(DB NULL)으로 읽는다. 잰 시간은 지금처럼 소수 첫째 자리, 명령줄 출력과 다른 칸은 그대로.
- 지금 동작 (읽은 것): `AnalysisQueue.rows` 가 NULL 을 `or 0.0` 으로 바꾸고, `AnalysisOutcome.elapsed_seconds` 기본값이 `0.0` 이며, `results.write_analysis` 가 `round()` 로 그대로 쓴다. `load_done_analysis` 는 비면 0, `import_done` 은 `or None` 으로 0 을 NULL 로 저장.
- 어긋남: 없음.
- 물은 것: 없음 (이슈에 구현 쪽 결정까지 적혀 있음: 상태로 나누지 않고 DB 값 하나로).
- 구현 방식: "모름"을 끝까지 `None` 으로 나른다 — `AnalysisOutcome.elapsed_seconds: float | None = None`, `QueueRow.elapsed_seconds: float | None`(DB 값 그대로), 쓸 때 `None` 이면 빈 칸, 읽을 때 빈 칸·0 이면 `None`. 버린 대안: 내부는 `0.0` 그대로 두고 쓸 때만 0 을 빈 칸으로 — "0 으로 채우지 않는다"는 원칙을 안쪽에서 계속 어기고, 진짜 0 과 모름을 나눌 수 없다.
- 만들 것: 재현 테스트, `analysis.py`·`analysis_queue.py`·`results.py` 몇 줄, `cli.py` 의 초 표시가 `None` 에서 깨지지 않게.
- 만들지 않을 것: DB·웹·API, 예전 값이 남은 종목(알려진 한계), 예상 시간 계산 (이슈 범위 밖).
- 완료 기준: 이슈의 완료 조건 3개.
- 확인 수단: 가짜 분석 서버로 도는 명령줄 `analyze` 테스트에서 `analysis.csv` 를 읽기, 옛 모양 파일로 `analyze --dry-run`.

## 수행한 변경

- `src/krx_screener/analysis.py`: `AnalysisOutcome.elapsed_seconds: float | None = None` (재지 않았으면 None).
- `src/krx_screener/analysis_queue.py`: `QueueRow.elapsed_seconds: float | None`, `rows()` 가 DB 값을 그대로 (`or 0.0` 제거).
- `src/krx_screener/results.py`: 쓸 때 None 이면 빈 칸, 읽을 때 빈 칸·0 이면 None.
- `src/krx_screener/cli.py`: 초 표시 두 곳을 `elapsed_seconds or 0` 으로 — None 에서 깨지지 않고 출력은 예전과 같다(0초).
- `tests/test_analyze_command.py`: 재현 테스트 8건 (실패·건너뜀 빈 칸, 가져온 분석 빈 칸, 잰 시간 소수 첫째 자리, 빈 칸·`0`·`0.0` 읽기 = 모름, 옛 파일의 빈 칸·`0.0` 가져오기 = DB NULL).

## 설계 결정

- 명령줄의 "N초" 출력은 재지 않은 경우에도 예전처럼 `0초` 로 둔다 (이슈: 명령줄 출력은 바뀌지 않는다). 지금 경로에서 그 줄에 None 이 오는 일은 없어 보이지만(가져온 분석은 다른 문구를 쓴다) 깨지지 않게 막았다.

## 검증 결과

이번에 돌린 결과:

- 재현 테스트를 먼저 쓰고 고치기 전에 돌림 → **5 failed, 3 passed** (잰 시간 1건과 옛 파일 가져오기 2건은 이미 맞았다 — `import_done` 이 0 을 NULL 로 저장하므로):
  ```
  test_failed_and_skipped_rows_have_a_blank_elapsed_cell:  AssertionError: assert '0.0' == ''
  test_a_stock_taken_from_the_servers_finished_analysis_has_a_blank_elapsed_cell:  AssertionError: assert '0.0' == ''
  test_a_blank_or_zero_elapsed_cell_reads_as_unknown[ / 0 / 0.0]:  AssertionError: assert 0.0 is None
  ```
- 고친 뒤: 관련 테스트 묶음(analyze·대기열·분석·대기열 명령·가져오기·처리 API) 221 passed, 전체 `pytest`(테스트 DB) **1692 passed**, skipped 없음, `ruff` 통과.
- 실제 명령 (테스트 DB, `--dry-run` 이라 쿼터 없음): 후보 3개(그중 서버가 받지 않는 `0126z0`)와 `elapsed_seconds` 가 `0.0`·`312.5` 인 옛 `analysis.csv` 로 `krx-screener analyze --dry-run` → DB 에 `000010` NULL, `0126z0` NULL(건너뜀), `000020` 312.5. `--dry-run` 은 내보내기를 쓰지 않아, 명령이 쓰는 것과 같은 `write_analysis(…, queue.all_outcomes(…))` 로 내보내 보니 `000010`·`0126z0` 은 빈 칸, `000020` 은 `312.5`.
- 화면·웹 API 는 `elapsed_seconds` 를 쓰지 않아(`frontend/src`, `routes_sessions.py` 에 없음) 화면 검증 대상이 아니다.
- 리뷰 반영(설명 한 줄) 뒤 다시: 전체 `pytest`(테스트 DB) **1692 passed**, skipped 없음, `ruff` 통과.

## 코드 리뷰

| 리뷰어 | 모델 | 걸린 시간 |
|---|---|---|
| 새 서브에이전트 (대화를 모름, 읽기만) | Claude Opus 5.5 | 약 1분 30초 |

막을 결함 없음. `elapsed_seconds` 를 읽는 곳(`to_outcome`, `import_done`, `done_durations`, `finish_item`→`mark_done` 의 `COALESCE`, `recover_item`, `skipped_outcome`, 웹 `process_codes`, `cli.py` 세 곳)에서 None 으로 깨지거나 동작이 바뀌는 곳이 없다는 보고. 새 테스트 5건이 HEAD 에서 실패하는 것도 저장소 밖 사본에서 확인했다고 함.

| 파일:줄 | 지적 | 판정 | 확인한 것 / 부적합 이유 |
|---|---|---|---|
| `src/krx_screener/processing.py` `process_item` 설명 | "걸린 시간은 재지 않아 0" 이 코드와 다름 (낮음) | 적합 — 반영 | "None, #132" 로 고침 |
| `tests/test_analyze_command.py` | 잰 시간이 실제 분석 → DB → `analysis.csv` 경로로 나오는지 보는 `analyze` 테스트가 없음 (낮음) | 부적합 | 이번 변경은 그 경로의 값을 바꾸지 않는다 (`rows()` 는 DB 값을 그대로 넘긴다). 가짜 서버의 분석은 시간이 거의 0 이라 그 경로로 "61.3" 같은 값을 보려면 시계를 바꿔 끼워야 해 범위를 넘는다 |

리뷰어 알림: 리뷰어가 HEAD 비교를 위해 처음에 `git stash`·`pop` 을 한 번 했다 (읽기 전용 지시 위반). 끝난 뒤 `git status`·`git diff --stat`·`git stash list` 로 작업 트리가 그대로(수정 5개 + 작업 기록)이고 남은 stash 가 없는 것을 직접 확인했다.

## 회고

1. 절차: 코드 리뷰를 맡긴 서브에이전트가 "읽기만" 지시에도 `git stash` 로 작업 트리를 건드렸다.
   - 겪은 일: HEAD 에서 새 테스트가 실패하는지 보려고 `stash`→`pop` 을 했다. 되돌아왔지만 `pop` 이 충돌했으면 커밋 전 구현을 잃을 수 있었다. 나도 #94 에서 같은 일을 했다 (실수 문제집 11).
   - 고칠 곳: `docs/workflow.md` "코드 리뷰" 의 리뷰어에게 주는 지시에 "작업 트리를 바꾸는 git 명령(`stash`·`checkout`·`restore`·`reset`)을 쓰지 말고, HEAD 와 비교하려면 `git worktree` 나 `git archive` 로 저장소 밖에 꺼내라" 한 줄.
   - 이미 막는가: 아니다. 리뷰 절차는 "대화를 모르는 서브에이전트에게 맡긴다"까지만 적고, 리뷰어가 작업 트리를 바꾸지 말라는 말이 없다 (내가 매번 "Read only" 를 적었지만 지켜지지 않았다).
   - 환경 탓인가: 그렇다. 지시문에 git 명령 제한이 없어 리뷰어가 가장 쉬운 방법을 골랐다.
   - 되풀이되는가: 그렇다. 실수 문제집 11(나, #94)과 이번(리뷰어)으로 같은 명령이 두 번 나왔다.

올리지 않는 것:
- 작업 기록의 `## 검토 (작업 전)` 절을 구현 뒤에 적었다: 절차("작업 전 검토"의 결과 기록)가 이미 있는데 지키지 않은 내 실수다. 실수 문제집 14 에 덧붙임.

## 다음 작업 핸드오프

- 열린 이슈 없음 (이 PR 머지 시).
- 받아들일지 정할 회고 제안: #94 "테스트 DB 켜는 법을 workflow.md 에", 이번 "리뷰어에게 작업 트리를 바꾸는 git 명령 금지".

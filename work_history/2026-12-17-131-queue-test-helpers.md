# 2026-12-17 #131 쓰이지 않게 된 AnalysisQueue.record·mark_running 을 테스트 도우미로

상위 에픽 #124 (구조 점검 후속 정리, 다시 열어 더한 하위 이슈). PR #133 (`risk:low`).

## 검토 (작업 전)

판정: 적절

- 선행: 없음.
- 과거 기록: `2026-12-17-127-process-one.md` (코드 리뷰 지적 2: 이 두 메서드가 `src/` 에서 안 쓰임, 그때 남긴 이유). 같은 에픽의 `refactor` 절차(시작 전 테스트, 단언 불변).
- 되짚기: #127 로 명령줄이 `AnalysisQueue.process` 를 쓰게 되어 `record`·`mark_running` 은 테스트만 상태를 만드는 데 쓴다. 제품 코드에서 지우고 같은 동작을 `tests/` 도우미로 옮긴다. 동작·출력 변화 없음, 화면 변화 없음.
- 어긋남: 등록 전에는 "테스트 준비 22곳을 고쳐야 한다"고 봤는데, `test_analysis_queue.py` 는 이미 파일 안의 작은 래퍼 `record()` 하나로 부르고 있어 그 래퍼 한 곳만 바꾸면 된다.
- 물은 것: 없음 (등록 전에 사용자가 "적절한 것만 등록하고 진행" — 이 이슈를 적절로 판정).
- 구현 방식: `tests/helpers.py` 에 `cli_session_id`·`record_outcome`·`mark_running`. 테스트는 대기열과 같은 연결을 쓴다 (`test_analysis_queue.py` 는 `queue._conn`). 버린 대안: `AnalysisQueue` 에 연결을 꺼내는 공개 속성을 더하기 — 테스트만을 위한 제품 코드가 다시 생긴다.
- 만들 것 / 만들지 않을 것 / 완료 기준: 이슈 그대로.
- 확인 수단: `grep`, 전체 `pytest`(테스트 DB). 외부 의존성 없음.

## 수행한 변경

- `src/krx_screener/analysis_queue.py`: `AnalysisQueue.record`·`mark_running` 삭제, 쓰이지 않게 된 `finish_item` import 삭제.
- `tests/helpers.py`: `cli_session_id(conn, as_of)`(없으면 `NotFoundError`), `record_outcome(conn, as_of, outcome, *, state_log_root)`(끝났으면 `processing.finish_item`, 아니면 `mark_failed` — 지운 `record` 와 같은 동작), `mark_running(conn, as_of, code)`.
- `tests/test_analysis_queue.py`: 파일 안의 `record()` 래퍼와 `mark_running` 2곳이 도우미를 부른다. `tests/test_queue_commands.py`·`tests/test_analyze_command.py`: `mark_running` 각 1곳.

## 설계 결정

- `test_record_*` 네 개, `test_a_failure_does_not_erase_an_existing_grade`, `test_mark_running_changes_only_that_stock` 은 이제 테스트 도우미(와 그 안의 `finish_item`·`SessionRepository`)를 검사한다. 단언은 그대로 두었다 (이슈 "단언 불변"). 지울지는 따로 정할 일 — 새 눈 점검도 "지우지 않고 남기는 쪽"으로 읽었다.
- 테스트가 `AnalysisQueue` 의 비공개 연결(`queue._conn`)을 쓴다 — 위 "버린 대안" 참고.

## 검증 결과

이번에 돌린 결과:

- 시작 전 (브랜치를 만든 직후, 코드를 고치기 전): 전체 `pytest`(테스트 DB) **1614 passed**, skipped 없음.
- 바꾼 뒤: 전체 **1614 passed**, skipped 없음. `.venv/bin/ruff check src tests` 통과.
- `grep -n "def record\\|def mark_running" src/krx_screener/analysis_queue.py` → 0줄. `src`·`tests`·`docs`·`README.md` 에 `queue.record`·`AnalysisQueue(...).mark_running` 호출 없음.
- 기존 테스트의 단언은 바꾸지 않았다 (`git diff main -- tests/` 에서 바뀐 줄은 도우미 import 와 부르는 줄 5개).
- 외부 의존성 없음.

## 코드 리뷰

| 리뷰어 | 모델 | 걸린 시간 |
|---|---|---|
| 새 서브에이전트 (대화를 모름, 읽기만) | Claude Opus 5.5 | 약 1분 |

높음·중간 없음. 도우미가 지운 메서드와 같은 SQL·같은 예외·같은 분기·같은 사유 문구를 쓰고, 지운 메서드를 부르는 곳이 남지 않았다는 보고.

| 파일:줄 | 지적 | 판정 | 확인한 것 / 부적합 이유 |
|---|---|---|---|
| `tests/helpers.py:52` | 세션이 없을 때의 오류 문구가 원래(`… 먼저 \`krx-screener run\` 을 실행하세요.`)보다 짧음 | 적합 — 반영 | 원래 문구로 맞춤. 이 문구를 보는 테스트는 없다 (예외 종류는 원래도 같았음) |
| `tests/helpers.py:46,57,66` | 도우미의 `conn` 에 타입 없음 (같은 모듈·`fakes.py` 는 있음) | 적합 — 반영 | `psycopg.Connection` |
| 이 기록 | PR 번호·위험도 라벨·회고가 비어 있음 | 적합 — 마감하며 채움 | 아래 |

반영한 뒤 다시 돌림: `ruff` 통과, 전체 `pytest`(테스트 DB) **1614 passed**, skipped 없음.

위험도: `risk:low` — ① 파급 범위(대기열 테스트의 준비)만 해당. ② 바꾼 제품 코드는 아무도 부르지 않던 메서드 삭제뿐, ③ 쿼터·DB 접속 정보·사용자 DB 에 닿지 않음.

## 회고

없음.

## 다음 작업 핸드오프

- 에픽 #124: 이 PR 이 머지되면 하위 이슈가 다시 모두 닫힌다. 구조 점검은 돌리지 않는다 (정한 것: 사용자).
- 다음 추천: #93 (장기 추세 조건 표시 열). #132 (`analysis.csv` 의 0.0) 는 우선순위 낮음, #93 뒤.

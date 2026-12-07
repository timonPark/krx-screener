# 2026-12-07 #92 에이전트 등급이 갈린 정도 (강세 / 약세 에이전트 수)

## 수행한 변경

- `scoring.py`: 강세(`BULLISH` = 매수·비중 확대), 약세(`BEARISH` = 비중 축소·매도) 등급을 `RATING_POINTS` 의 부호로 정한다.
- `repository.py`: 종목을 읽을 때(`items`, `get_item`) 저장된 에이전트별 등급(`item_agent_ratings`)에서 강세·약세 에이전트 수를 센다 (`Item.agents_bullish`, `agents_bearish`). 저장한 등급이 하나도 없으면 `None`.
- `routes_sessions.py`: 종목 응답에 `agents_bullish`·`agents_bearish` (정수 또는 `null`).
- `summary_report.py`: 보고서(마크다운·HTML) "종목별 결과" 표에 `강세 / 약세` 열(`3 / 2`, 없으면 `—`), "후보와 점수의 기준" 절에 뜻 설명.
- `frontend/src/types.ts`·`mock.ts`: 응답 계약에 맞춰 필드만 추가 (화면 표시는 #96).
- 문서: `GLOSSARY.md`(강세 / 약세 에이전트 수), `docs/backend-design.md`, `docs/api-testing.md`, `docs/frontend-spec.md`(응답 예시).

## 설계 결정 (이슈의 "결정할 것")

- 지표: **강세 / 약세 에이전트 수**. 사용자가 추천안을 승인했다. 표준편차·최고최저 차이보다 화면·보고서에서 바로 읽힌다.
- 저장하지 않고 **조회할 때 센다**: 에이전트별 등급이 이미 DB 에 있어 스키마 변경·이전 세션 채우기가 필요 없다.
- API 필드 이름: `agents_bullish`, `agents_bearish` (기존 `agents_rated`·`agents_total` 과 같은 꼴). — 가정, 확인 요청
- 등급을 낸 에이전트가 적을 때(1개 등): 그대로 보인다. 몇 개가 냈는지는 `agents_rated` 로 안다. 하나도 없으면 `null`/`—`. — 가정, 확인 요청
- `analysis.csv`: 넣지 않았다 (평가점수 자체가 없는 파일). — 가정, 확인 요청
- 강세·약세 리서처(에이전트)도 다른 에이전트와 똑같이 센다 (평가점수와 같은 규칙).

## 위험도

- 파급 범위: 해당 (세션 조회 응답·보고서는 화면 전체가 쓴다)
- 변경 주기: 해당 (`repository` 의 종목 조회는 핵심 코드)
- 민감도: 해당 없음 (읽기만, 쿼터·외부 호출·사용자 DB 변경 없음)
- → `risk:medium`

## 검증 결과

- 테스트를 먼저 써서 실패(12개)를 확인한 뒤 구현했다.
- `ruff check src tests` 통과, `npm run typecheck`·`npm run lint`·`npm run build` 통과, `pytest` 전체 1592개 통과 (테스트 DB 사용).
- 개발 DB 의 실제 세션(2026-11-27, 완료 219종목)을 `serve` 로 조회: 219종목 모두 값이 나왔고, 평가점수 −0.3 인 종목들이 `1 / 5`·`3 / 6` 등으로 구별된다. 보고서 마크다운에 열과 설명이 나온다.
- 화면에는 아직 표시하지 않는다 (#96).

## 다음 작업 핸드오프

- #96: 세션 조회 화면의 평가점수 옆에 `agents_bullish`·`agents_bearish` 를 표시 (값이 `null` 이면 빈 칸). `mock.ts` 의 끝난 종목에도 예시 값을 넣을 것.
- 에픽 #95 본문의 #91 체크박스.

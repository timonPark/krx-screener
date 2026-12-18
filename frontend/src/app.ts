import { api, ApiError } from './api.js';
import { config } from './config.js';
import { criteriaText } from './criteria.js';
import type { CriteriaText } from './criteria.js';
import { createNotice } from './notice.js';
import type { Notice, NoticeSource } from './notice.js';
import { reportHref } from './report.js';
import { retryPlan, serverAccepts } from './retry.js';
import { sessionHasMarks, trendView } from './trend.js';
import type { TrendView } from './trend.js';
import type { RetryPlan } from './retry.js';
import type { Build, BuildState, ChartName, Counts, Item, ItemState, Session, SessionDetail, Summary, ThemeSummary } from './types.js';

// id 로 요소를 찾는다. 없으면 어느 id 인지 알려 주며 멈춘다 (index.html 과 어긋난 것이다).
function $<T extends HTMLElement = HTMLElement>(id: string): T {
  const el: HTMLElement | null = document.getElementById(id);
  if (!el) throw new Error(`화면에 #${id} 요소가 없습니다.`);
  return el as T;
}

type FilterKey = 'all' | ItemState;
type SortKey = 'seq' | 'score' | 'rank';

interface State {
  sessions: Session[];
  sessionId: string | null;
  data: SessionDetail | null;
  filter: FilterKey;
  sort: SortKey;
  pollTimer: number | undefined;
  busy: boolean;
  buildState: BuildState;
  refreshSeq: number; // 조회를 보낼 때마다 올린다: 가장 최근에 보낸 조회의 응답만 화면에 반영한다
}

const state: State = {
  sessions: [], sessionId: null, data: null, filter: 'all', sort: 'seq', pollTimer: undefined, busy: false, buildState: 'ready', refreshSeq: 0,
};

const STATUS_LABEL: Record<ItemState, string> = { pending: '대기', running: '처리 중', done: '완료', failed: '실패' };
const GRADE_CLASS: Record<string, string> = { '매수': 'g-buy', '비중 확대': 'g-overweight', '보유': 'g-hold', '비중 축소': 'g-underweight', '매도': 'g-sell' };
const FLOW_CLASS: Record<string, string> = { '양호': 'flow-good', '부분': 'flow-partial', '약함': 'flow-weak' };

// 목록을 만드는 중의 상태 (#56): building 만드는 중 · ready 완성 · failed 실패 · interrupted 만들던 서버가 죽음
const BUILD_STAGE: Record<string, string> = { prices: '시세', flow: '수급', sector: '업종·기업 설명' };
const BUILD_SUFFIX: Record<string, string> = { building: ' · 만드는 중', failed: ' · 실패', interrupted: ' · 중단됨' };
const BUILD_NOT_READY: Record<string, string> = {
  building: '목록을 만드는 중입니다. 끝난 뒤에 쓸 수 있습니다.',
  failed: '목록을 만들지 못했습니다. 같은 기준일로 다시 뽑으세요.',
  interrupted: '목록을 만들다 서버가 멈췄습니다. 같은 기준일로 다시 뽑으세요.',
};
const READY: Build = { state: 'ready', stage: '', done: 0, total: 0, error: '' };
const buildOf = (data: SessionDetail | null): Build => data?.session.build || READY;

// 처리 구간 입력 (오프셋: 건너뛸 개수, 개수: 보낼 개수)
interface Range {
  offset: number;
  count: number;
  valid: boolean;
}

// ---------- 형식 ----------
const HTML_ESCAPE: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = (v: unknown): string => String(v ?? '').replace(/[&<>"']/g, (c: string): string => HTML_ESCAPE[c] ?? c);
const fmtInt = (n: number | null | undefined): string => (n == null ? '—' : Number(n).toLocaleString('ko-KR'));
const fmtEok = (won: number | null | undefined): string => (won == null ? '—' : `${Math.round(won / 1e8).toLocaleString('ko-KR')}억`);
const kst: Intl.DateTimeFormat = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const kstTime: Intl.DateTimeFormat = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const p: Record<string, string> = Object.fromEntries(
    kst.formatToParts(new Date(iso)).map((x: Intl.DateTimeFormatPart): [string, string] => [x.type, x.value]),
  );
  return `${p.month}-${p.day} ${p.hour}:${p.minute}`;
}
const sessionLabel = (s: Session): string => `${s.as_of}-${String(s.id).replace(/-/g, '').slice(0, 8)}`;
// 점수는 저장값(−2 ~ +2)에 100 을 곱한 정수로 보인다 (#76). 저장값·정렬·순위는 그대로다.
function fmtScore(s: number | null | undefined): string {
  if (s == null) return '';
  const n: number = Math.round(Math.abs(s) * 100);   // 부호를 떼고 반올림해서 −0.005 → 0 처럼 −0 이 되지 않게 한다
  const sign: string = n === 0 ? '' : s > 0 ? '+' : '−';
  return sign + String(n);
}
function fmtMinutes(m: number): string {
  if (m < 60) return `${m}분`;
  const h: number = Math.floor(m / 60);
  const r: number = m % 60;
  return r ? `${h}시간 ${r}분` : `${h}시간`;
}
function prevBusinessDay(): string {
  const now: Date = new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Seoul' }));
  const d: Date = new Date(now);
  do { d.setDate(d.getDate() - 1); } while (d.getDay() === 0 || d.getDay() === 6);
  const pad = (n: number): string => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

// ---------- 알림 ----------
const notice: Notice = createNotice($('error-notice'));
// from: 'action' = 누른 동작이 실패 (이어지는 조회가 성공해도 둔다), 'refresh' = 화면을 불러오다 실패 (다음 조회가 성공하면 사라진다)
function showError(err: unknown, from: NoticeSource = 'refresh'): void {
  if (!err) { notice.clear(); return; }
  notice.show(err instanceof ApiError ? err.message : String(err), from);
}

// ---------- 데이터 ----------
async function loadSessions(selectId?: string): Promise<void> {
  state.sessions = await api.listSessions();
  const sel: HTMLSelectElement = $<HTMLSelectElement>('session');
  sel.innerHTML = state.sessions.length
    ? state.sessions.map((s: Session, i: number): string => `<option value="${esc(s.id)}">${esc(sessionLabel(s))}${esc(BUILD_SUFFIX[s.build?.state] || '')}${i === 0 ? ' (최근)' : ''}</option>`).join('')
    : '<option value="">세션 없음 — 새 목록을 뽑으세요</option>';
  state.sessionId = selectId || state.sessions[0]?.id || null;
  if (state.sessionId) sel.value = state.sessionId;
}

// 쉬는 중에 조회를 다시 부르는 간격(ms). 0 이면 부르지 않는다 (예시 모드는 화면 밖에서 데이터가 바뀌지 않는다)
const idleMs = (): number => (config.mock ? 0 : config.idlePollMs);
const tabVisible = (): boolean => document.visibilityState !== 'hidden';

async function refresh(): Promise<void> {
  clearTimeout(state.pollTimer);
  state.refreshSeq += 1;
  const seq: number = state.refreshSeq;
  if (!state.sessionId) { state.data = null; render(); return; }
  try {
    const data: SessionDetail = await api.getSession(state.sessionId);
    if (seq !== state.refreshSeq) return;   // 그 사이에 더 나중에 보낸 조회가 있다: 이 응답은 옛 상태라 버린다 (다음 조회가 화면과 예약을 맡는다)
    state.data = data;
    notice.clearIfFromRefresh();   // 동작이 실패해서 띄운 오류는 이 조회가 성공해도 지우지 않는다
    const was: BuildState = state.buildState;
    state.buildState = buildOf(state.data).state;
    if (was === 'building' && state.buildState !== 'building') await loadSessions(state.sessionId);   // 세션 목록의 '만드는 중' 표시를 지운다
  } catch (err) {
    if (seq !== state.refreshSeq) return;
    showError(err);
  }
  render();
  scheduleRefresh();
}

// 다음 조회를 예약한다: 만드는 중 2초, 처리 중 10초, 그 밖(쉬는 중)은 idlePollMs 마다 (탭이 보일 때만)
function scheduleRefresh(): void {
  const building: boolean = buildOf(state.data).state === 'building';
  if (state.data?.processing || building) {
    const ms: number = building ? (config.mock ? config.mockBuildPollMs : config.buildPollMs) : (config.mock ? config.mockPollMs : config.pollMs);
    state.pollTimer = setTimeout(refresh, ms);
  } else if (idleMs() > 0 && state.sessionId && tabVisible()) {
    state.pollTimer = setTimeout(idleTick, idleMs());
  }
}

// 쉬는 중의 조회. 기다리는 동안 탭이 숨겨졌으면 부르지 않고 멈춘다 (다시 보이면 visibilitychange 가 바로 한 번 부르고 이어 간다)
function idleTick(): void {
  if (tabVisible()) void refresh();
}

// ---------- 그리기 ----------
function render(): void {
  const d: SessionDetail | null = state.data;
  const items: Item[] = d?.items || [];
  const total: number = d?.session.total ?? items.length;
  const c: Counts = d?.counts || { pending: 0, running: 0, done: 0, failed: 0 };
  const build: Build = buildOf(d);

  // 세션 정보
  $('m-asof').textContent = d?.session.as_of || '—';
  $('m-created').textContent = d ? fmtDateTime(d.session.created_at) : '—';
  $('m-total').textContent = d && build.state === 'ready' ? fmtInt(total) : '—';
  // 필터 문구는 이 세션이 목록을 뽑을 때 쓴 조건으로 만든다 (#57). 세션이 없으면 —
  const text: CriteriaText = d ? criteriaText(d.session.criteria) : { filter: '—', extra: '—' };
  $('m-filter').textContent = text.filter;
  $('m-extra').textContent = text.extra;

  // 갱신 표시
  const building: boolean = build.state === 'building';
  $('poll-dot').classList.toggle('live', !!d?.processing || building);
  const last: string = kstTime.format(new Date());
  const everyMs: number = building ? (config.mock ? config.mockBuildPollMs : config.buildPollMs) : (config.mock ? config.mockPollMs : config.pollMs);
  const idleSuffix: string = idleMs() > 0 && state.sessionId ? ` · ${idleMs() / 1000}초마다 확인` : '';   // 쉬는 중에도 가끔 확인한다
  $('poll-text').textContent = building
    ? `목록 만드는 중 · ${everyMs / 1000}초마다 갱신 · 마지막 ${last}`
    : d?.processing
      ? `처리 중 · ${everyMs / 1000}초마다 갱신 · 마지막 ${last}`
      : `마지막 갱신 ${last}${idleSuffix}`;

  // 진행
  const processed: number = c.done + c.failed;
  $('p-processed').textContent = `${processed} / ${total}`;
  const keys: ItemState[] = ['done', 'running', 'failed', 'pending'];
  keys.forEach((k: ItemState): void => { $(`p-${k}`).textContent = String(c[k]); });
  const pct = (n: number): string => (total ? `${(n / total) * 100}%` : '0%');
  $('b-done').style.width = pct(c.done);
  $('b-failed').style.width = pct(c.failed);
  $('b-running').style.width = pct(c.running);

  $('stale-notice').hidden = !d?.rank_stale;
  renderBuild(build);

  renderChips(c, total);
  renderRows(items, total);
  renderProcess(items, total);
  renderOrganize(c, d);
  renderSummary(d);
}

function renderBuild(build: Build): void {
  $('build-card').hidden = build.state === 'ready';
  if (build.state === 'ready') return;
  $('build-bar-wrap').hidden = build.state !== 'building';
  if (build.state === 'building') {
    const label: string = BUILD_STAGE[build.stage] || '시세';
    const known: boolean = build.total > 0;
    $('build-title').textContent = '목록을 만드는 중입니다';
    $('build-detail').textContent = known ? `${label} 조회 ${fmtInt(build.done)} / ${fmtInt(build.total)}` : `${label} 조회 준비 중`;
    $('build-bar').style.width = known ? `${Math.min(100, (build.done / build.total) * 100)}%` : '0%';
    $('build-hint').textContent = '시세를 처음 받을 때는 전종목(약 2,400개)이라 약 20분 걸립니다. 같은 기준일을 다시 뽑으면 훨씬 빠릅니다. '
      + '화면을 닫거나 새로고침해도 서버가 계속 만듭니다.';
  } else if (build.state === 'failed') {
    $('build-title').textContent = '목록을 만들지 못했습니다';
    $('build-detail').textContent = build.error;
    $('build-hint').textContent = '같은 기준일로 다시 뽑으면 이 목록은 지워지고 새로 만듭니다.';
  } else {
    $('build-title').textContent = '목록을 만들다 서버가 멈췄습니다';
    $('build-detail').textContent = '';
    $('build-hint').textContent = '같은 기준일로 다시 뽑으면 이 목록은 지워지고 새로 만듭니다.';
  }
}

function renderChips(c: Counts, total: number): void {
  const defs: Array<[FilterKey, string, number]> = [['all', '전체', total], ['pending', '대기', c.pending], ['running', '처리 중', c.running], ['done', '완료', c.done], ['failed', '실패', c.failed]];
  $('chips').innerHTML = defs.map(([key, label, n]: [FilterKey, string, number]): string =>
    `<button type="button" class="chip" data-filter="${key}" aria-pressed="${state.filter === key}">${label} <span class="num">${n}</span></button>`).join('');
}

function sortItems(list: Item[]): Item[] {
  const arr: Item[] = list.slice();
  if (state.sort === 'score') arr.sort((a: Item, b: Item): number => ((b.score ?? -99) - (a.score ?? -99)) || (a.seq - b.seq));
  else if (state.sort === 'rank') arr.sort((a: Item, b: Item): number => ((a.rank ?? 1e9) - (b.rank ?? 1e9)) || (a.seq - b.seq));
  else arr.sort((a: Item, b: Item): number => a.seq - b.seq);
  return arr;
}

function scoreCell(it: Item): string {
  if (it.state !== 'done' || it.score == null) return '<span class="faint">—</span>';
  const s: number = it.score;
  const w: number = Math.round((Math.min(Math.abs(s), 2) / 2) * 30);
  const cls: string = s > 0 ? 'pos' : s < 0 ? 'neg' : '';
  return `<div class="score"><span class="num score-val ${cls}">${fmtScore(s)}</span>`
    + `<span class="score-bar" aria-hidden="true">${w ? `<span class="${cls}" style="width:${w}px"></span>` : ''}</span></div>`
    + `<div class="tiny">에이전트 <span class="num">${it.agents_rated}/${it.agents_total}</span>${splitText(it)}</div>`;
}

// 강세·약세 에이전트 수 (#96). 같은 평가점수라도 의견이 갈린 종목(3 · 3)과 모두 보유인 종목(0 · 0)을 구별한다.
// 등급을 하나도 읽지 못해 null 이면 보이지 않는다 (0 · 0 으로 채우지 않는다)
function splitText(it: Item): string {
  if (it.agents_bullish == null || it.agents_bearish == null) return '';
  return ` · 강세 <span class="num">${it.agents_bullish}</span> · 약세 <span class="num">${it.agents_bearish}</span>`;
}

function statusSub(it: Item): string {
  if (it.state === 'done') return fmtDateTime(it.analyzed_at);
  if (it.state === 'failed') {
    const why: string = it.error_message || '실패';
    return serverAccepts(it.code) ? `${why} · 아래 '실패한 종목 다시 처리' 로 재시도` : why;   // 서버가 받지 않는 형식의 코드는 다시 보내도 실패해서 재시도 안내를 붙이지 않는다
  }
  if (it.state === 'running') return '분석 중';
  return '';
}

// 보고서 칸: TradingAgents-KR 의 보고서 번호(report_id). 주소 틀을 정하면 그 보고서 화면으로 가는 링크가 된다.
function reportCell(it: Item): string {
  if (!it.report_id) return '<span class="faint">—</span>';
  const href: string | null = reportHref(config.reportUrlTemplate, it.report_id);
  if (!href) return `<span class="num" style="font-size:12px">${esc(it.report_id)}</span>`;
  return `<a class="num" style="font-size:12px" href="${esc(href)}" target="_blank" rel="noopener">${esc(it.report_id)}</a>`;
}

function renderRows(items: Item[], total: number): void {
  const stale: boolean = !!state.data?.rank_stale;
  const visible: Item[] = sortItems(items.filter((it: Item): boolean => state.filter === 'all' || it.state === state.filter));
  const marked: boolean = sessionHasMarks(items);   // 장기 추세 "기록 없음"은 세션 단위 (#134)
  $('rows').innerHTML = visible.map((it: Item): string => {
    const flowCls: string = FLOW_CLASS[it.flow_status] || 'flow-unknown';
    const flowLabel: string = FLOW_CLASS[it.flow_status] ? it.flow_status : '미확인';
    const flowTitle: string = it.foreign_net_5d == null
      ? '최근 5거래일 순매수를 읽지 못함 (수급 0 아님)'
      : `외국인 ${fmtInt(it.foreign_net_5d)}주 · 기관 ${fmtInt(it.institution_net_5d)}주 (5거래일)`;
    const flags: string = (it.is_caution ? '<span class="flag">투자주의</span>' : '') + (it.is_foreign ? '<span class="flag">외국기업</span>' : '');
    const trend: TrendView = trendView(it, state.data?.session.criteria?.trend ?? null, marked);   // 장기 추세 (#134, 표시만)
    const grade: string = it.state === 'done' && it.decision_label
      ? `<span class="grade ${GRADE_CLASS[it.decision_label] || 'g-hold'}">${esc(it.decision_label)}</span>`
      : '<span class="faint">—</span>';
    const rank: string = it.rank == null
      ? '<span class="num rank faint">—</span>'
      : `<span class="num rank${stale ? ' stale' : ''}">${it.rank}</span>${stale ? '<div class="stale-tag">낡음</div>' : ''}`;
    return `<tr class="${it.state === 'running' ? 'is-running' : ''}">
      <td class="r num muted">${it.seq}</td>
      <td class="nw"><div class="name">${esc(it.name)}${flags}</div><div class="sub"><span class="num">${esc(it.code)}</span> · ${esc(it.market)}</div></td>
      <td class="theme"><div class="sector">${esc(it.sector_name) || '<span class="faint">—</span>'}</div><div class="desc" title="${esc(it.description)}">${esc(it.description)}</div></td>
      <td class="nw"><span class="flow ${flowCls}" title="${esc(flowTitle)}"><i aria-hidden="true"></i>${flowLabel}</span></td>
      <td class="nw"><span class="trend trend-${trend.kind}" title="${esc(trend.title)}">${esc(trend.text)}</span></td>
      <td class="r num">${fmtInt(it.close)}</td>
      <td class="r num">${fmtEok(it.avg_trading_value)}</td>
      <td class="r num">${it.rsi == null ? '—' : Number(it.rsi).toFixed(1)}</td>
      <td class="nw"><span class="status st-${it.state}"><i aria-hidden="true"></i>${STATUS_LABEL[it.state] || esc(it.state)}</span><div class="tiny">${esc(statusSub(it))}</div></td>
      <td class="nw">${grade}</td>
      <td class="nw">${scoreCell(it)}</td>
      <td class="r nw">${rank}</td>
      <td class="nw">${reportCell(it)}</td>
    </tr>`;
  }).join('');
  const buildState: BuildState = buildOf(state.data).state;
  $('empty').textContent = buildState === 'building' ? '목록을 만드는 중입니다.' : buildState === 'ready' ? '조건에 맞는 종목이 없습니다.' : '완성된 목록이 없습니다.';
  $('empty').hidden = visible.length > 0;
  $('row-count').textContent = `${fmtInt(total)}개 중 ${fmtInt(visible.length)}개 표시`;
}

function readRange(): Range {
  const offset: number = Number($<HTMLInputElement>('offset').value);
  const count: number = Number($<HTMLInputElement>('count').value);
  const valid: boolean = Number.isInteger(offset) && offset >= 0 && Number.isInteger(count) && count > 0;
  return { offset, count, valid };
}

function renderProcess(items: Item[], total: number): void {
  const processing: boolean = !!state.data?.processing;
  const { offset, count, valid }: Range = readRange();
  const inRange: Item[] = valid ? items.filter((it: Item): boolean => it.seq > offset && it.seq <= offset + count) : [];
  // 구간 처리는 끝난 종목과 실패한 종목을 보내지 않는다 (실패는 아래 '실패한 종목 다시 처리' 버튼으로, #77)
  const todo: number = inRange.filter((it: Item): boolean => it.state !== 'done' && it.state !== 'failed').length;
  const skippedDone: number = inRange.filter((it: Item): boolean => it.state === 'done').length;
  const skippedFailed: number = inRange.filter((it: Item): boolean => it.state === 'failed').length;
  const end: number = Math.min(total, offset + count);

  $('range').textContent = valid && offset < total ? `${offset + 1}–${end}` : '—';
  $('eta').textContent = valid ? fmtMinutes(todo * config.minutesPerItem) : '—';
  $<HTMLInputElement>('offset').disabled = processing;
  $<HTMLInputElement>('count').disabled = processing;

  let hint: string = '누르면 바로 시작 응답을 받고 처리는 뒤에서 진행됩니다. 진행 상황은 위 표에서 갱신됩니다.';
  let disabled: boolean = state.busy || !state.data;
  const build: Build = buildOf(state.data);
  if (build.state !== 'ready') {
    hint = BUILD_NOT_READY[build.state] ?? ''; disabled = true;
  } else if (processing) {
    const cur: Item | undefined = items.find((it: Item): boolean => it.state === 'running');
    hint = `이 세션은 이미 처리 중입니다${cur ? ` (지금 ${cur.seq}번 ${cur.name})` : ''}. 서버에 취소 기능이 없어 중간에 멈출 수 없습니다.`;
    disabled = true;
  } else if (!valid) {
    hint = '오프셋은 0 이상, 개수는 1 이상의 정수로 입력하세요.'; disabled = true;
  } else if (offset >= total) {
    hint = `오프셋이 종목 수(${total})보다 크거나 같습니다.`; disabled = true;
  } else if (todo === 0) {
    hint = skippedFailed
      ? '이 구간의 종목은 모두 끝났거나 실패했습니다. 다른 구간을 고르세요 (실패한 종목은 아래 버튼으로 다시 처리합니다).'
      : '이 구간의 종목은 모두 끝났습니다. 다른 구간을 고르세요.';
    disabled = true;
  } else {
    const skipped: string[] = [];
    if (skippedDone) skipped.push(`끝난 ${skippedDone}개`);
    if (skippedFailed) skipped.push(`실패한 ${skippedFailed}개`);
    hint = `이 구간에서 ${todo}개를 보냅니다${skipped.length ? ` (${skipped.join('·')}는 건너뜀)` : ''}. ` + hint;
  }
  $<HTMLButtonElement>('start-btn').disabled = disabled;
  $('start-btn').textContent = processing ? '처리 중…' : '처리 시작';
  $('start-hint').textContent = hint;
  renderRetry(items, processing, build);
}

// "실패한 종목 다시 처리" 버튼 (#77): 세션 전체의 실패한 종목을 한꺼번에 다시 보낸다. 서버가 받지 않는 형식의 코드는 뺀다.
// 서버에 이미 끝난 분석이 있으면 백엔드가 쿼터 없이 가져오고(#75), 없는 종목만 새로 분석한다 (쿼터).
function renderRetry(items: Item[], processing: boolean, build: Build): void {
  const { retry, excluded }: RetryPlan = retryPlan(items);
  const n: number = retry.length;
  const note: string = excluded.length ? ` 서버가 받지 않는 형식의 코드 ${excluded.length}개는 뺍니다.` : '';
  let hint: string;
  let disabled: boolean = state.busy || !state.data || build.state !== 'ready' || processing;
  if (build.state !== 'ready') {
    hint = BUILD_NOT_READY[build.state] ?? '';
  } else if (processing) {
    hint = '이 세션을 처리하는 동안에는 누를 수 없습니다.';
  } else if (n === 0) {
    hint = excluded.length
      ? `다시 보낼 실패한 종목이 없습니다. 서버가 받지 않는 형식의 코드 ${excluded.length}개는 다시 처리해도 실패합니다.`
      : '실패한 종목이 없습니다.';
    disabled = true;
  } else {
    hint = `실패한 ${n}개를 다시 처리합니다. 서버에 이미 끝난 분석이 있으면 쿼터 없이 가져오고, 없는 종목만 새로 분석합니다`
      + ` (새로 분석하면 약 ${fmtMinutes(n * config.minutesPerItem)}, 분석 쿼터 최대 ${n}번).${note}`;
  }
  $<HTMLButtonElement>('retry-btn').disabled = disabled;
  $('retry-btn').textContent = `실패한 종목 다시 처리 (${n}개)`;
  $('retry-hint').textContent = hint;
}

function renderOrganize(c: Counts, d: SessionDetail | null): void {
  const remaining: number = c.pending + c.running;
  const btn: HTMLButtonElement = $<HTMLButtonElement>('organize-btn');
  btn.textContent = d?.ranked_at ? '정리 다시 실행' : '정리 실행';
  const build: Build = buildOf(d);
  if (build.state !== 'ready') { btn.disabled = true; $('organize-hint').textContent = BUILD_NOT_READY[build.state] ?? ''; return; }
  if (!d || !d.session.total) { btn.disabled = true; $('organize-hint').textContent = ''; return; }
  if (remaining > 0) {
    btn.disabled = true;
    $('organize-hint').textContent = `남은 ${remaining}개가 끝나야 실행할 수 있습니다`;
  } else {
    btn.disabled = state.busy;
    $('organize-hint').textContent = d.ranked_at && !d.rank_stale
      ? `최신 순위입니다 (${fmtDateTime(d.ranked_at)})`
      : (c.failed ? `실패 ${c.failed}개는 비교에서 제외됩니다` : '실행할 수 있습니다');
  }
}

// 정리 요약 (정리할 때 저장한 업종별 해석과 종합 평가). 정리하기 전에는 보이지 않는다.
// 개수 분포 글: 키는 한국어 표기이고 순서가 정해져 있다. hideZero 면 0 인 항목을 뺀다
function distText(counts: Record<string, number>, hideZero: boolean): string {
  const parts: string[] = Object.entries(counts)
    .filter(([, n]: [string, number]): boolean => !hideZero || n > 0)
    .map(([label, n]: [string, number]): string => `${label} ${n}`);
  return parts.join(' · ') || '—';
}
const asNumber = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const fmtSigned = (n: number | null): string => (n == null ? '—' : `${n > 0 ? '+' : ''}${fmtInt(n)}`);
const fmtAvgScore = (s: number | null): string => (s == null ? '—' : fmtScore(s) || '0');

// 종합 평가의 수치 칸: [이름, 값]
function marketStats(s: Summary): Array<[string, string]> {
  const m: Summary['market'] = s.market;
  const rows: Array<[string, string]> = [
    ['점수가 있는 후보', `${fmtInt(m.scored_count)}개`],
    ['평균 평가점수', fmtAvgScore(m.avg_score)],
    ['등급', distText(m.rating_counts, false)],
    ['수급 상태', distText(m.flow_counts, false)],
  ];
  const u: Record<string, unknown> | null = m.universe_stats;
  const evaluated: number | null = asNumber(u?.evaluated);
  if (u && evaluated) {
    rows.push(['시세를 확인한 전종목', `${fmtInt(evaluated)}개`]);
    const failEach: Record<string, unknown> = (u.fail_each ?? {}) as Record<string, unknown>;
    Object.keys(failEach).filter((k: string): boolean => k.startsWith('above_ma')).sort((a: string, b: string): number => (a.length - b.length) || a.localeCompare(b)).forEach((k: string): void => {
      const fail: number | null = asNumber(failEach[k]);
      if (fail != null) rows.push([`${k.replace('above_ma', '')}일선 위`, `${((100 * (evaluated - fail)) / evaluated).toFixed(1)}%`]);
    });
    const cand: number | null = asNumber(u.candidates);
    if (cand != null) rows.push(['후보 조건 통과', `${fmtInt(cand)}개 (${((100 * cand) / evaluated).toFixed(1)}%)`]);
  }
  return rows;
}

function themeRow(t: ThemeSummary): string {
  return `<tr>
      <td class="nw"><div class="name">${esc(t.name)}</div><div class="sub"><span class="num">${esc(t.code) || '—'}</span></div></td>
      <td class="r num">${t.item_count}</td>
      <td class="r num">${fmtAvgScore(t.avg_score)}</td>
      <td class="nw">${esc(distText(t.rating_counts, true))}</td>
      <td class="nw">${esc(distText(t.flow_counts, false))}</td>
      <td class="r num">${t.avg_rsi == null ? '—' : Math.round(t.avg_rsi)}</td>
      <td class="r num">${fmtSigned(t.foreign_net_5d)}</td>
      <td class="r num">${fmtSigned(t.institution_net_5d)}</td>
      <td class="interp">${esc(t.interpretation)}</td>
    </tr>`;
}

// 차트는 서버가 그린 SVG 다 (화면과 HTML 보고서가 같은 그림을 쓴다). 그림을 새로 받는 것은 정리했을 때뿐이라, 같은 정리면 다시 그리지 않는다
// (조회가 10초마다 도는데 그때마다 <img> 를 바꾸면 그림이 깜빡이고 다시 받는다).
const MARKET_CHARTS: Array<[ChartName, string]> = [
  ['rating', '등급 분포'], ['flow', '수급 상태 분포'], ['breadth', '전종목 시장 폭'], ['breadth-trend', '전종목 시장 폭 추이'],
];
const THEME_CHARTS: Array<[ChartName, string]> = [['theme-score', '업종별 평균 평가점수'], ['theme-ratings', '업종별 등급 구성']];

function chartsHtml(list: Array<[ChartName, string]>, d: SessionDetail, s: Summary): string {
  // 전종목 수치를 저장하지 않았거나 시세를 하나도 확인하지 못한(evaluated 0) 목록은 시장 폭을 그리지 않는다 (서버 summary.breadth() 와 같은 조건, #141)
  const hasUniverse: boolean = (asNumber(s.market.universe_stats?.evaluated) ?? 0) !== 0;
  const trend: unknown = s.market.universe_stats?.breadth_trend;
  const hasTrend: boolean = Array.isArray(trend) && trend.length > 0;   // 시장 폭 추이를 저장하기 전(#94 이전)에 만든 목록은 추이를 그리지 않는다 (서버도 404)
  const drawable: Partial<Record<ChartName, boolean>> = { breadth: hasUniverse, 'breadth-trend': hasTrend };   // 키 오타는 타입 검사가 잡는다
  const figures: string[] = list
    .filter(([name]: [ChartName, string]): boolean => drawable[name] ?? true)
    .flatMap(([name, label]: [ChartName, string]): string[] => {
      const href: string | null = api.chartHref(d.session.id, name, s.created_at);
      return href ? [`<figure class="chart"><a href="${esc(href)}" target="_blank" rel="noopener"><img src="${esc(href)}" alt="${esc(label)}" loading="lazy"></a></figure>`] : [];
    });
  return figures.join('');
}

function setCharts(id: string, key: string, html: string): void {
  const el: HTMLElement = $(id);
  if (el.dataset.key === key) return;
  el.dataset.key = key;
  el.innerHTML = html;
}

function renderSummary(d: SessionDetail | null): void {
  const s: Summary | null = d?.summary ?? null;
  $('summary-card').hidden = !s;
  if (!d || !s) return;
  $('summary-meta').textContent = `정리 ${fmtDateTime(s.created_at)}${d.rank_stale ? ' · 낡음 (정리 이후 다시 분석된 종목이 있습니다)' : ''}`;
  const mdHref: string | null = api.reportHref(d.session.id, 'md');
  const htmlHref: string | null = api.reportHref(d.session.id, 'html');
  const mdLink: HTMLAnchorElement = $<HTMLAnchorElement>('report-link');
  const htmlLink: HTMLAnchorElement = $<HTMLAnchorElement>('report-html-link');
  mdLink.hidden = !mdHref; mdLink.href = mdHref ?? '#';
  htmlLink.hidden = !htmlHref; htmlLink.href = htmlHref ?? '#';
  $('report-note').hidden = !!mdHref;
  const key: string = `${d.session.id}|${s.created_at}`;
  const market: string = chartsHtml(MARKET_CHARTS, d, s);
  setCharts('charts-market', key, market || '<p class="faint">예시 모드에서는 서버가 차트를 그리지 못해 볼 수 없습니다.</p>');
  setCharts('charts-themes', key, s.themes.length ? chartsHtml(THEME_CHARTS, d, s) : '');
  $('market-text').textContent = s.market.assessment;
  $('market-stats').innerHTML = marketStats(s).map(([name, value]: [string, string]): string => `<div><dt>${esc(name)}</dt><dd>${esc(value)}</dd></div>`).join('');
  $('theme-rows').innerHTML = s.themes.map(themeRow).join('');
  $('summary-note').textContent = s.themes.length
    ? '평가점수는 위 조회 표와 같이 저장값에 100 을 곱해 보입니다. 해석 문장과 내려받는 보고서는 저장값(−2 ~ +2)으로 적습니다.'
    : '점수가 있는 후보가 없어 업종별 해석이 없습니다.';
}

// ---------- 동작 ----------
async function withBusy(fn: () => Promise<unknown>): Promise<void> {
  state.busy = true; render();
  try { await fn(); showError(null); } catch (err) { showError(err, 'action'); } finally { state.busy = false; }
  await refresh();
}

$<HTMLSelectElement>('session').addEventListener('change', (): void => {
  state.sessionId = $<HTMLSelectElement>('session').value; showError(null); void refresh();
});
$<HTMLSelectElement>('sort').addEventListener('change', (): void => { state.sort = $<HTMLSelectElement>('sort').value as SortKey; render(); });
$('chips').addEventListener('click', (e: Event): void => {
  const b: HTMLElement | null = (e.target as Element).closest<HTMLElement>('[data-filter]');
  if (b) { state.filter = b.dataset.filter as FilterKey; render(); }
});
['offset', 'count'].forEach((id: string): void => { $(id).addEventListener('input', render); });

$('new-list').addEventListener('submit', (e: Event): void => {
  e.preventDefault();
  const asOf: string = $<HTMLInputElement>('asof').value;
  const btn: HTMLButtonElement = $<HTMLButtonElement>('new-list-btn');
  btn.disabled = true; btn.textContent = '뽑는 중…';
  void withBusy(async (): Promise<void> => {
    let s: Session;
    try {
      s = await api.createSession(asOf);
    } catch (err) {
      // 같은 기준일 목록을 이미 만드는 중이면 그 세션으로 옮겨서 진행을 보여 주고, 메시지는 알림으로 남는다
      if (err instanceof ApiError && err.status === 409 && err.body.session_id) await loadSessions(err.body.session_id);
      throw err;
    }
    await loadSessions(s.id);   // 응답은 만들기를 시작한 세션이다. 진행은 이어지는 조회(refresh)가 보여 준다
    state.filter = 'all'; state.sort = 'seq';
    $<HTMLInputElement>('offset').value = '0';
  }).finally((): void => { btn.disabled = false; btn.textContent = '새 목록 뽑기'; });
});

$('process').addEventListener('submit', (e: Event): void => {
  e.preventDefault();
  const { offset, count, valid }: Range = readRange();
  if (!valid) return;
  void withBusy((): Promise<unknown> => api.process(state.sessionId, offset, count));
});

$('retry-btn').addEventListener('click', (): void => {
  const n: number = retryPlan(state.data?.items ?? []).retry.length;
  if (!n) return;
  // 쿼터를 쓰는 일이라 한 번 확인한다. 취소하면 아무것도 보내지 않는다
  const ok: boolean = window.confirm(
    `실패한 ${n}개를 다시 처리합니다.\n서버에 이미 끝난 분석이 있으면 쿼터 없이 가져오고, 없는 종목만 새로 분석합니다.\n`
    + `새로 분석하면 약 ${fmtMinutes(n * config.minutesPerItem)}이 걸리고 분석 쿼터를 최대 ${n}번 씁니다.\n계속할까요?`,
  );
  if (!ok) return;
  void withBusy((): Promise<unknown> => api.processFailed(state.sessionId));
});

$('organize-btn').addEventListener('click', (): void => {
  void withBusy(async (): Promise<void> => {
    await api.organize(state.sessionId);
    state.sort = 'rank'; $<HTMLSelectElement>('sort').value = 'rank';
  });
});

// 숨겨졌던 탭이 다시 보이면 바로 한 번 조회한다 (그 사이 다른 곳이 처리를 시작했을 수 있다). 동작 중에는 동작이 끝나고 조회한다.
document.addEventListener('visibilitychange', (): void => {
  if (tabVisible() && state.sessionId && !state.busy) void refresh();
});

// ---------- 시작 ----------
void (async function init(): Promise<void> {
  $('mock-tag').hidden = !config.mock;
  $<HTMLInputElement>('asof').value = prevBusinessDay();
  try {
    await loadSessions();
  } catch (err) {
    showError(err);
  }
  await refresh();
})();

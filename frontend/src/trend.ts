// 장기 추세 칸 (#134): 종목의 네 가지 장기 추세 표시(#93)를 "충족 개수/판정한 개수 + 기호"와 항목별 설명으로 바꾼다.
// DOM 이 없는 순수 함수라 Node 로도 돌린다. 후보를 거르거나 정렬하지 않는다 (표시만).
import type { Item, TrendCriteria } from './types.js';

export type TrendKey = 'trend_above_long_ma' | 'trend_long_ma_rising' | 'trend_above_year_low' | 'trend_near_year_high';
export const TREND_KEYS: readonly TrendKey[] = ['trend_above_long_ma', 'trend_long_ma_rising', 'trend_above_year_low', 'trend_near_year_high'];

export const MARK_YES: string = '●';
export const MARK_NO: string = '○';
export const MARK_NA: string = '–';   // 판정 불가 (이력이 모자람). 거짓(○)과 다르다
export const NO_RECORD: string = '기록 없음';   // 장기 추세 기능 전에 만든 세션 (조건 기록에 trend 가 없고 값도 없다)
export const UNDETERMINED: string = '판정 불가';

export interface TrendView {
  text: string;   // 칸에 보이는 글. 예: "3/4 ●○●●", "판정 불가 ––––", "기록 없음"
  title: string;  // 마우스를 올리면 보이는 항목별 설명 (줄바꿈으로 나눔). 기록 없음이면 빈 글
  kind: 'marks' | 'undetermined' | 'none';
}

// 항목 이름. 세션이 쓴 값(criteria.trend)이 있으면 그 값으로, 없으면(값은 있는데 기록이 없는 세션) 기간 없이
export function trendLabels(trend: TrendCriteria | null): Record<TrendKey, string> {
  if (!trend) {
    return {
      trend_above_long_ma: '장기 이동평균선 위',
      trend_long_ma_rising: '장기 이동평균선 상승',
      trend_above_year_low: '52주 최저가보다 충분히 높음',
      trend_near_year_high: '52주 최고가에 가까움',
    };
  }
  const pct = (n: number): string => (Number.isInteger(n) ? String(n) : n.toFixed(1));
  return {
    trend_above_long_ma: `${trend.long_ma}일선 위`,
    trend_long_ma_rising: `${trend.long_ma}일선 상승 (${trend.rising_days}거래일 전보다)`,
    trend_above_year_low: `52주 최저가 +${pct(trend.above_year_low_pct)}% 이상`,
    trend_near_year_high: `52주 최고가 -${pct(trend.near_year_high_pct)}% 이내`,
  };
}

const answer = (v: boolean | null): string => (v === null ? UNDETERMINED : v ? '예' : '아니오');
const mark = (v: boolean | null): string => (v === null ? MARK_NA : v ? MARK_YES : MARK_NO);

export function trendView(item: Pick<Item, TrendKey>, trend: TrendCriteria | null): TrendView {
  const values: (boolean | null)[] = TREND_KEYS.map((k: TrendKey): boolean | null => item[k]);
  const known: boolean[] = values.filter((v: boolean | null): v is boolean => v !== null);
  if (known.length === 0 && !trend) return { text: NO_RECORD, title: '', kind: 'none' };
  const labels: Record<TrendKey, string> = trendLabels(trend);
  const title: string = TREND_KEYS.map((k: TrendKey): string => `${labels[k]}: ${answer(item[k])}`).join('\n');
  const marks: string = values.map(mark).join('');
  if (known.length === 0) return { text: `${UNDETERMINED} ${marks}`, title, kind: 'undetermined' };
  const met: number = known.filter((v: boolean): boolean => v).length;
  return { text: `${met}/${known.length} ${marks}`, title, kind: 'marks' };
}

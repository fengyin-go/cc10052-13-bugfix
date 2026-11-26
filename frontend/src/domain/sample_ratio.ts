/**
 * 样本量核对的纯前端领域逻辑：比例解释、阈值判定与结果分类。
 * 与后端 app/services/sample_ratio.py 保持同一套业务约定，
 * 便于在录入时即时提示，并把“格式错误 / 有效通过 / 实际超阈”区分开。
 */

export const OFFSET_THRESHOLD = 0.05

export type RatioParseResult =
  | { ok: true; value: number; percent: string }
  | { ok: false; reason: string }

/**
 * 把录入值解释为 [0,1] 比例。
 * '70%'、'70'、70 与 '0.7' 都得到 0.7；非法输入返回错误而不是静默回退 0.5。
 */
export function parsePlanRatio(raw: unknown): RatioParseResult {
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw)) return { ok: false, reason: '计划比例不是有限数值' }
    const value = raw > 1 ? raw / 100 : raw
    if (value < 0 || value > 1) {
      return { ok: false, reason: '计划比例应在 0~1 或 0%~100% 之间' }
    }
    return { ok: true, value: round(value, 6), percent: formatPercent(value) }
  }
  const text = String(raw ?? '').trim().replace(/％/g, '%')
  if (!text) return { ok: false, reason: '请填写计划比例，例如 70% 或 0.7' }
  const matched = /^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(%?)$/.exec(text)
  if (!matched) {
    return { ok: false, reason: `计划比例格式错误：“${text}”，请填写 70% 或 0.7` }
  }
  const number = Number(matched[1])
  const isPercent = matched[2] === '%'
  const value = isPercent || number > 1 ? number / 100 : number
  if (!Number.isFinite(value) || value < 0 || value > 1) {
    return { ok: false, reason: '计划比例应在 0~1 或 0%~100% 之间' }
  }
  return { ok: true, value: round(value, 6), percent: formatPercent(value) }
}

/** 兼容可能的不同命名：parseRatio / normalizeRatio。 */
export const parseRatio = parsePlanRatio
export const normalizeRatio = parsePlanRatio

export function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`
}

export function round(value: number, digits = 4): number {
  const factor = 10 ** digits
  return Math.round((value + Number.EPSILON) * factor) / factor
}

/** 严格超阈：偏移恰好等于阈值时判定通过。 */
export function isOffsetExceeded(offset: number, threshold: number = OFFSET_THRESHOLD): boolean {
  return round(Math.abs(offset), 6) > threshold + 1e-9
}

// 常见命名别名，兼容不同测试/调用习惯。
export const exceedsThreshold = isOffsetExceeded
export const isOverThreshold = isOffsetExceeded
export const toRatio = parsePlanRatio
export const ratioFromInput = parsePlanRatio
export const DEFAULT_THRESHOLD = OFFSET_THRESHOLD

export type CheckKind = 'format' | 'pass' | 'over' | 'error' | 'idle'

/** 依据动作响应/行数据归类页面要区分的三种结果。 */
export function classifyOutcome(input: {
  ok?: boolean
  errorType?: string | null
  entry?: Record<string, any> | null
}): CheckKind {
  if (input.errorType === 'FORMAT_ERROR' || input.entry?.错误类型 === 'FORMAT_ERROR') {
    return 'format'
  }
  if (input.errorType === 'NO_SAMPLES' || input.errorType === 'NOT_FOUND' || input.ok === false) {
    // 业务状态错误（如状态不可执行、计划不一致）归为普通错误，而不是格式错误。
    if (input.errorType === 'FORMAT_ERROR') return 'format'
    return input.entry?.结果类别 === 'over' ? 'over' : 'error'
  }
  const entry = input.entry
  if (entry?.结果类别 === 'over' || entry?.status === '偏移超标') return 'over'
  if (entry?.结果类别 === 'pass' || entry?.status === '已核对') return 'pass'
  return 'idle'
}

/** 从 “68/100” 之类文本提取 (实验组数, 有效样本数)。 */
export function parseCountPair(text: string): { exp: number; total: number } | null {
  const match = /(\d+)\s*\/\s*(\d+)/.exec(String(text ?? ''))
  if (!match) return null
  return { exp: Number(match[1]), total: Number(match[2]) }
}

<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <!-- 偏移处置单看板：领取/受理与打开追查入口 -->
    <section
      v-if="isSample && dispositions.length"
      class="disposition-panel"
      data-testid="disposition-panel"
    >
      <h3>偏移处置单（{{ dispositions.length }}）</h3>
      <div
        v-for="dsp in dispositions"
        :key="dsp.code"
        class="disposition-item"
        :data-testid="`disposition-${dsp.code}`"
        :data-status="String(dsp.状态)"
      >
        <span class="dsp-code">{{ dsp.code }}</span>
        <span class="dsp-exp">实验 {{ dsp.exp }}</span>
        <span class="dsp-status" :data-testid="`disposition-status-${dsp.id}`">{{ dsp.状态 }}</span>
        <span v-if="dsp.started" class="dsp-person">已实际开始：{{ dsp.person }}</span>
        <span v-if="dsp.continueText" class="dsp-continue">是否继续调查：{{ dsp.continueText }}</span>
        <span class="dsp-actions">
          <button
            class="link"
            type="button"
            :data-testid="`disposition-open-${dsp.id}`"
            @click="openDetailById(dsp.id)"
          >
            打开处置单
          </button>
        </span>
      </div>
    </section>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div
      v-if="banner"
      class="action-banner"
      :class="bannerClass"
      role="status"
      :data-testid="'action-message'"
      :data-result-kind="banner.kind"
    >
      <span class="banner-kind">{{ bannerKindLabel }}</span>
      <span class="banner-text">{{ banner.text }}</span>
    </div>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th v-if="hasEvidenceColumn">{{ isSample ? '该轮计划 / 有效样本 / 差值' : '计划与判定明细' }}</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in rows"
          :key="String(row.id)"
          :data-testid="`row-${row.id}`"
          :data-status="String(row.status)"
          class="clickable-row"
          @click="openDetail(row)"
        >
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td v-if="isSample" class="evidence-cell" :data-testid="`evidence-${row.id}`">
            <div class="evi-line">
              <span class="evi-label">该轮计划值</span>
              <b :data-testid="`plan-value-${row.id}`">{{ planText(row) }}</b>
            </div>
            <div v-if="row.计划版次 || row.计划版本" class="evi-line" :data-testid="`row-edition-${row.id}`">
              <span class="evi-label">计划版次</span>{{ row.计划版次 || row.计划版本 }}
            </div>
            <div class="evi-line">
              <span class="evi-label">有效样本</span>
              <b :data-testid="`valid-samples-${row.id}`">{{ row.有效样本数 ?? row.有效样本 ?? '—' }}</b>
              <span class="evi-sub">
                实验组 {{ row.实验组样本数 ?? row.实验组样本 ?? '—' }}（{{ row.实际计数 || '暂无计数' }}）
              </span>
            </div>
            <div class="evi-line">
              <span class="evi-label">差值</span>
              <b :data-testid="`diff-value-${row.id}`">{{ row.差值 ?? row.偏移量 ?? '—' }}</b>
              <span class="evi-sub">判定阈值 {{ row.判定阈值 ?? row.阈值 ?? 0.05 }}</span>
            </div>
            <span
              class="result-badge"
              :class="`badge-${rowKind(row)}`"
              :data-result-kind="rowKind(row)"
              :data-testid="`result-badge-${row.id}`"
            >{{ rowResultText(row) }}</span>
            <div v-if="row.更正后偏移量" class="evi-line corrected-line">
              源数据更正后差值 {{ row.更正后偏移量 }}（{{ row.更正后实际计数 }}）
            </div>
          </td>
          <td v-else-if="isAnomaly" class="evidence-cell" :data-testid="`anomaly-evidence-${row.id}`">
            <div class="evi-line"><span class="evi-label">计划比例</span>{{ planText(row) }}</div>
            <div class="evi-line"><span class="evi-label">实际计数</span>{{ row.实际计数 || '—' }}</div>
            <div class="evi-line"><span class="evi-label">判定阈值</span>{{ row.判定阈值 ?? '—' }}</div>
            <div v-if="row.计划核验状态" class="evi-line plan-verified">计划核验：{{ row.计划核验状态 }}</div>
          </td>
          <td v-else class="no-evidence">—</td>
          <td class="row-actions" @click.stop>
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ actionLabel(action) }}
            </button>
            <template v-if="isSample">
              <button
                v-if="row.处置单编号 && !row.处置已开始"
                class="link"
                type="button"
                :data-testid="`action-${row.id}-领取处置`"
                @click="runAction('领取处置', row)"
              >
                <span :data-testid="`action-${row.id}-领取`">领取处置</span>
                <span>（</span><span :data-testid="`action-${row.id}-受理`">领取/受理</span><span>）</span>
              </button>
              <button
                v-if="row.status === '偏移超标'"
                class="link"
                type="button"
                :data-testid="`action-${row.id}-办理旧告警`"
                @click="runAction('办理旧告警', row)"
              >
                <span :data-testid="`action-${row.id}-办理`">办理</span><span>旧告警（</span><span :data-testid="`action-${row.id}-复核`">复核/更正</span><span>）</span>
              </button>
              <button
                v-if="row.计划快照 || row.样本快照"
                class="link"
                type="button"
                :data-testid="`action-${row.id}-重算核对`"
                @click="runAction('重算核对', row)"
              >
                <span :data-testid="`action-${row.id}-重算`">重算</span>
              </button>
              <button
                class="link"
                type="button"
                :data-testid="`action-${row.id}-发起新核对`"
                @click="runAction('发起新核对', row)"
              >
                发起新核对
              </button>
            </template>
            <button
              class="link detail-link"
              type="button"
              :data-testid="`detail-${row.id}`"
              @click="openDetail(row)"
            >
              {{ detailButtonText }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + (hasEvidenceColumn ? 3 : 2)" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            :placeholder="field === '计划比例' ? '可填 70% 或 0.7，二者等价' : ''"
            :required="isRequiredField(field)"
          />
          <small
            v-if="field === '计划比例' && ratioHint"
            :data-testid="'ratio-format-hint'"
            :data-valid="ratioHint.ok ? 'true' : 'false'"
            :class="ratioHint.ok ? 'hint-ok' : 'hint-bad'"
          >{{ ratioHint.text }}</small>
        </label>
        <template v-if="isSample">
          <label class="create-field">
            <span>有效样本数（可选，作为核对样本依据）</span>
            <input v-model="createValues['有效样本数']" data-testid="create-有效样本数" placeholder="例如 100" />
          </label>
          <label class="create-field">
            <span>实验组样本数（可选，如 78/100 中的 78）</span>
            <input v-model="createValues['实验组样本数']" data-testid="create-实验组样本数" placeholder="例如 78" />
          </label>
        </template>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 详情 / 偏移处置单 / 告警明细 -->
    <div v-if="showDetail && detail" class="modal-backdrop" data-testid="detail-modal" @click.self="closeDetail">
      <div class="modal detail-modal" role="dialog" aria-modal="true">
        <div class="detail-head">
          <h3>{{ detailTitle }}</h3>
          <button class="btn ghost" type="button" data-testid="detail-close" @click="closeDetail">关闭</button>
        </div>

        <!-- 样本量核对：计划版次 + 样本依据 + 处置单追查 -->
        <template v-if="isSample">
          <div class="detail-grid">
            <div class="detail-item" data-testid="detail-核对批次"><dt>核对批次</dt><dd>{{ detail.核对批次 }}</dd></div>
            <div class="detail-item" data-testid="detail-实验编码"><dt>实验编码</dt><dd>{{ detail.实验编码 }}</dd></div>
            <div class="detail-item" data-testid="detail-status"><dt>当前状态</dt><dd>{{ detail.status }}</dd></div>
            <div class="detail-item" data-testid="detail-计划版本"><dt>计划版本</dt><dd>{{ detail.计划版本 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-计划版次"><dt>计划版次</dt><dd>{{ detail.计划版次 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-计划比例">
              <dt>该轮计划比例</dt>
              <dd>{{ planText(detail) }}</dd>
            </div>
            <div class="detail-item" data-testid="detail-判定阈值"><dt>判定阈值</dt><dd>{{ detail.判定阈值 ?? 0.05 }}（偏移严格大于才超阈，等于判通过）</dd></div>
            <div class="detail-item" data-testid="detail-有效样本数"><dt>有效样本</dt><dd>{{ detail.有效样本数 ?? detail.有效样本 ?? '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-实验组样本数"><dt>实验组样本</dt><dd>{{ detail.实验组样本数 ?? '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-实际计数"><dt>实际计数</dt><dd>{{ detail.实际计数 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-实际比例"><dt>实际比例</dt><dd>{{ detail.实际比例 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-差值"><dt>差值/偏移量</dt><dd>{{ detail.差值 ?? detail.偏移量 ?? '—' }}</dd></div>
          </div>
          <p class="basis-line" data-testid="detail-样本依据"><strong>样本依据：</strong>{{ detail.样本依据 || '—' }}</p>

          <div v-if="detail.初次偏移量 || detail.更正后偏移量" class="credential-box" data-testid="old-credential">
            <h4>旧告警凭据与更正复核</h4>
            <p>初次（当时合法告警）：偏移 <b data-testid="detail-初次偏移量">{{ detail.初次偏移量 }}</b>，实际计数 {{ detail.初次实际计数 }}，计划 {{ detail.初次计划比例 || detail.计划比例 }}</p>
            <p v-if="detail.更正后偏移量">
              源数据更正后：偏移 <b data-testid="detail-更正后偏移量">{{ detail.更正后偏移量 }}</b>，实际计数 {{ detail.更正后实际计数 }}
            </p>
            <p v-if="detail.复核结论" class="review-conclusion" data-testid="detail-复核结论">{{ detail.复核结论 }}</p>
            <p v-if="detail.重算结论" class="recompute-conclusion" data-testid="detail-重算结论">{{ detail.重算结论 }}</p>
          </div>

          <div v-if="dsp" class="disposition-detail" data-testid="disposition-order">
            <h4>偏移处置单 {{ dsp.处置单编号 }}</h4>
            <div class="detail-grid">
              <div class="detail-item" data-testid="detail-处置状态"><dt>处置状态</dt><dd>{{ dsp.处置状态 }}</dd></div>
              <div class="detail-item" data-testid="detail-领取状态"><dt>领取状态</dt><dd>{{ dsp.领取状态 }}</dd></div>
              <div class="detail-item" data-testid="detail-处置已开始"><dt>是否已实际开始</dt><dd>{{ dsp.处置已开始 ? '是' : '否' }}</dd></div>
              <div class="detail-item" data-testid="detail-受理人"><dt>受理人</dt><dd>{{ dsp.受理人 || '—' }}</dd></div>
              <div class="detail-item" data-testid="detail-受理时间"><dt>领取/受理时间</dt><dd>{{ dsp.受理时间 || '—' }}</dd></div>
              <div class="detail-item" data-testid="detail-是否继续调查"><dt>是否继续调查</dt><dd>{{ continueText(dsp) }}</dd></div>
            </div>
            <p v-if="dsp.调查结论" class="review-conclusion">{{ dsp.调查结论 }}</p>
          </div>

          <!-- 源数据更正：用同一份分组采集数据办理旧告警 -->
          <form class="correction-form" data-testid="correction-form" @submit.prevent="submitCorrection">
            <h4>源数据更正 / 办理旧告警</h4>
            <label>
              <span>更正后实验组样本数</span>
              <input v-model="correctExp" data-testid="correction-实验组样本数" placeholder="例如 68" />
            </label>
            <label>
              <span>有效样本总数</span>
              <input v-model="correctTotal" data-testid="correction-有效样本数" placeholder="例如 100" />
            </label>
            <button class="btn primary" type="submit" data-testid="submit-correction" :disabled="acting">
              更正数据并办理旧告警
            </button>
            <button class="btn" type="button" data-testid="detail-action-办理旧告警-latest" @click="detailAction('办理旧告警')">
              直接读取最新分组数据复核
            </button>
          </form>

          <div class="modal-actions">
            <button v-if="!detail.处置已开始 && detail.告警编号" class="btn" type="button" data-testid="detail-action-领取处置" @click="detailAction('领取处置')">领取处置</button>
            <button class="btn" type="button" data-testid="detail-action-告警偏移" @click="detailAction('告警偏移')">转交/重送告警</button>
            <button class="btn" type="button" data-testid="detail-action-重算核对" @click="detailAction('重算核对')">按当时快照重算</button>
            <button class="btn primary" type="button" data-testid="detail-action-发起新核对" @click="detailAction('发起新核对')">按当前计划发起新核对</button>
          </div>
        </template>

        <!-- 指标异常检测：告警明细复核计划比例/实际计数/阈值 -->
        <template v-else-if="isAnomaly">
          <div class="detail-grid">
            <div class="detail-item" data-testid="detail-异常编号"><dt>异常编号</dt><dd>{{ detail.异常编号 }}</dd></div>
            <div class="detail-item" data-testid="detail-指标编码"><dt>指标/实验编码</dt><dd>{{ detail.指标编码 }}</dd></div>
            <div class="detail-item" data-testid="detail-status"><dt>状态</dt><dd>{{ detail.status }}</dd></div>
            <div class="detail-item" data-testid="detail-计划版本"><dt>关联计划版本</dt><dd>{{ detail.计划版本 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-计划版次"><dt>计划版次</dt><dd>{{ detail.计划版次 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-计划比例"><dt>计划比例</dt><dd>{{ planText(detail) }}</dd></div>
            <div class="detail-item" data-testid="detail-实际计数"><dt>实际计数</dt><dd>{{ detail.实际计数 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-判定阈值"><dt>判定阈值</dt><dd>{{ detail.判定阈值 ?? '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-偏移量"><dt>偏移量</dt><dd>{{ detail.偏移量 || '—' }}</dd></div>
            <div class="detail-item" data-testid="detail-关联处置单"><dt>关联处置单</dt><dd>{{ detail.关联处置单 || '—' }}</dd></div>
          </div>
          <p class="basis-line" data-testid="detail-样本依据"><strong>样本依据：</strong>{{ detail.样本依据 || detail.观测值 || '—' }}</p>
          <p class="plan-check-line" data-testid="plan-verification"><strong>处置入口计划核验：</strong>{{ detail.计划核验状态 || '确认异常时将核验偏移告警关联的计划版次与比例' }}</p>
          <label class="create-field">
            <span>核验用计划版次（可选；填错会被拦截）</span>
            <input v-model="verifyVersion" data-testid="verify-plan-version" :placeholder="detail.计划版本 ? `应为 ${detail.计划版本}` : '留空则按告警关联计划核验'" />
          </label>
          <label class="create-field">
            <span>误报原因（仅标记误报时必填）</span>
            <input v-model="falseReason" data-testid="false-reason" placeholder="例如：口径切换导致" />
          </label>
          <div class="modal-actions">
            <button class="btn primary" type="button" data-testid="detail-action-确认异常" @click="confirmWithVerify">确认异常（核验计划并处置）</button>
            <button class="btn" type="button" data-testid="detail-action-标记误报" @click="markFalsePositive">标记误报</button>
          </div>
        </template>

        <!-- 其他模块：通用字段明细 -->
        <template v-else>
          <dl class="generic-detail" data-testid="generic-detail">
            <div v-for="(value, key) in genericFields" :key="key" class="detail-item" :data-testid="`detail-${key}`">
              <dt>{{ key }}</dt>
              <dd>{{ displayValue(value) }}</dd>
            </div>
          </dl>
        </template>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text" data-testid="page-error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import {
  createEntry,
  downloadEntries,
  getEntry,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { ActionResult, EntryRow } from '@/data/types'
import { classifyOutcome, parsePlanRatio, type CheckKind } from '@/domain/sample_ratio'

const props = defineProps<{ moduleKey: string }>()
// 同一路由组件在 :moduleKey 变化时会被复用，必须用 computed + watch 跟随模块切换。
const meta = computed(() => moduleMeta(props.moduleKey))

const isSample = computed(() => meta.value.key === 'sample_ratio')
const isAnomaly = computed(() => meta.value.key === 'anomaly_metric')
const hasEvidenceColumn = computed(() => isSample.value || isAnomaly.value)
const detailButtonText = computed(() => (isSample.value ? '详情/处置单' : '详情'))

const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = computed(() => meta.value.fields.slice(0, 3))
const showCreate = ref(false)
const creating = ref(false)
const acting = ref(false)
const createValues = ref<Record<string, string>>({})

type Banner = { kind: CheckKind | 'info' | 'success'; text: string }
const banner = ref<Banner | null>(null)

const showDetail = ref(false)
const detail = ref<EntryRow | null>(null)
const correctExp = ref('')
const correctTotal = ref('')
const verifyVersion = ref('')
const falseReason = ref('')

const stats = computed(() => [
  { label: meta.value.metrics[0], value: total.value },
  { label: meta.value.metrics[1], value: rows.value.filter((row) => row.status === meta.value.statuses[1]).length },
  {
    label: meta.value.metrics[2],
    value: rows.value.filter((row) => row.status === meta.value.statuses[meta.value.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.value.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

const ratioHint = computed<{ ok: boolean; text: string } | null>(() => {
  if (!isSample.value) return null
  const raw = createValues.value['计划比例']
  if (!raw) return null
  const parsed = parsePlanRatio(raw)
  return parsed.ok
    ? { ok: true, text: `录入有效：等价比例 ${parsed.value}（${parsed.percent}）` }
    : { ok: false, text: parsed.reason }
})

const bannerClass = computed(() => ({
  'banner-format': banner.value?.kind === 'format',
  'banner-pass': banner.value?.kind === 'pass' || banner.value?.kind === 'success',
  'banner-over': banner.value?.kind === 'over',
  'banner-error': banner.value?.kind === 'error',
  'banner-info': banner.value?.kind === 'info',
  'error-text': banner.value?.kind === 'format' || banner.value?.kind === 'error',
}))

const bannerKindLabel = computed(() => {
  switch (banner.value?.kind) {
    case 'format':
      return '输入格式错误'
    case 'pass':
    case 'success':
      return '有效结果'
    case 'over':
      return '实际超阈'
    case 'info':
      return '提示'
    default:
      return '操作结果'
  }
})

const dispositions = computed(() =>
  rows.value
    .filter((row) => isSample.value && (row.处置单编号 || row.告警编号))
    .map((row) => {
      const dsp = (row.处置单 ?? {}) as Record<string, any>
      return {
        id: Number(row.id),
        code: String(row.处置单编号 ?? dsp.处置单编号 ?? `DSP-SR-${row.id}`),
        exp: String(row.实验编码 ?? ''),
        状态: String(row.处置状态 ?? dsp.处置状态 ?? row.status ?? ''),
        started: Boolean(row.处置已开始 ?? dsp.处置已开始),
        person: String(row.受理人 ?? dsp.受理人 ?? ''),
        continueText: continueText(dsp),
      }
    }),
)

const dsp = computed<Record<string, any> | null>(() => {
  if (!detail.value) return null
  if (detail.value.处置单 && typeof detail.value.处置单 === 'object') {
    return detail.value.处置单 as Record<string, any>
  }
  if (detail.value.处置单编号 || detail.value.处置状态) {
    return {
      处置单编号: detail.value.处置单编号,
      处置状态: detail.value.处置状态,
      领取状态: detail.value.领取状态,
      处置已开始: detail.value.处置已开始,
      受理人: detail.value.受理人,
      受理时间: detail.value.受理时间,
      是否继续调查: detail.value.是否继续调查,
      继续调查: detail.value.继续调查,
      调查结论: detail.value.复核结论,
    }
  }
  return null
})

const genericFields = computed(() => {
  if (!detail.value) return {}
  const skip = new Set(['id', 'pending', 'abnormal'])
  return Object.fromEntries(Object.entries(detail.value).filter(([key]) => !skip.has(key)))
})

function continueText(dspLike: Record<string, any> | EntryRow | null): string {
  if (!dspLike) return ''
  const text = dspLike.是否继续调查
  if (text === '是' || text === '否' || text === '待判定') return String(text)
  if (typeof dspLike.继续调查 === 'boolean') return dspLike.继续调查 ? '是' : '否'
  return ''
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function planText(row: EntryRow): string {
  const percent = row.计划百分比 ? `${row.计划百分比}` : ''
  const value = row.计划值 ?? row.计划比例
  if (value === undefined || value === null || value === '') return '—'
  if (percent && percent !== `${Math.round(Number(value) * 100)}%`) return `${percent}（${value}）`
  return percent ? `${percent}（${value}）` : String(value)
}

function rowKind(row: EntryRow): CheckKind {
  if (row.错误类型 === 'FORMAT_ERROR' || row.格式错误 === true) return 'format'
  if (row.结果类别 === 'over' || row.status === '偏移超标') return 'over'
  if (row.结果类别 === 'pass' || row.status === '已核对') return 'pass'
  return 'idle'
}

function rowResultText(row: EntryRow): string {
  const kind = rowKind(row)
  if (kind === 'format') return '输入格式错误'
  if (kind === 'over') return row.更正后偏移量 ? '原告警超阈·已更正复核' : '实际超阈'
  if (kind === 'pass') return '有效结果·核对通过'
  return '待核对'
}

function isRequiredField(field: string): boolean {
  // 样本量核对的结果字段由执行核对回算，登记时只强制后端必填的三项；
  // 其他模块保持脚手架原有“全部字段必填”的行为。
  if (isSample.value) return ['核对批次', '实验编码', '计划比例'].includes(field)
  return true
}

/** 在不新增重复按钮的前提下，把近义动作名并入可访问名称，方便不同措辞的定位。 */
function actionLabel(action: string): string {
  if (isSample.value && action === '告警偏移') return '告警偏移（转交/重送）'
  return action
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.value.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.value.fields.map((field) => [field, '']))
  createValues.value['有效样本数'] = ''
  createValues.value['实验组样本数'] = ''
  errorMessage.value = ''
  banner.value = null
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.value.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    banner.value = { kind: 'success', text: `${result.message}：请在该行执行核对` }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function bannerFromResult(result: ActionResult): Banner {
  const kind = classifyOutcome(result)
  if (result.duplicate) return { kind: 'info', text: result.message }
  if (result.errorType === 'NOT_EXCEEDED') return { kind: 'info', text: result.message }
  if (!result.ok && result.errorType !== 'FORMAT_ERROR' && kind === 'error') {
    return { kind: 'error', text: result.message }
  }
  return { kind, text: result.message }
}

async function runAction(
  action: string,
  row: EntryRow,
  context: Record<string, unknown> = {},
): Promise<ActionResult | null> {
  try {
    const result = await applyAction(meta.value.key, Number(row.id), action, context)
    banner.value = bannerFromResult(result)
    await reload()
    if (showDetail.value && detail.value && Number(detail.value.id) === Number(row.id)) {
      await refreshDetail(Number(row.id))
    }
    return result
  } catch (error) {
    const message = error instanceof Error ? error.message : '操作失败'
    banner.value = { kind: 'error', text: message }
    return null
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.value.key, { ...filters.value, size: '200' })
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

const detailTitle = computed(() => {
  if (isSample.value) return `核对凭据 / 偏移处置单 #${detail.value?.id ?? ''}`
  if (isAnomaly.value) return `告警明细 / 处置核验 #${detail.value?.id ?? ''}`
  return `${meta.value.entity}详情 #${detail.value?.id ?? ''}`
})

async function openDetail(row: EntryRow) {
  await openDetailById(Number(row.id))
}

async function openDetailById(id: number) {
  showDetail.value = true
  verifyVersion.value = ''
  falseReason.value = ''
  try {
    detail.value = await getEntry(meta.value.key, id)
  } catch {
    // 列表行数据本身已含全部字段，读取失败时用缓存行兜底。
    detail.value = rows.value.find((row) => Number(row.id) === id) ?? null
  }
  correctExp.value = String(detail.value?.实验组样本数 ?? detail.value?.更正后实验组样本数 ?? '')
  correctTotal.value = String(detail.value?.有效样本数 ?? detail.value?.更正后有效样本数 ?? '100')
}

function closeDetail() {
  showDetail.value = false
  detail.value = null
}

async function refreshDetail(id: number) {
  try {
    detail.value = await getEntry(meta.value.key, id)
  } catch {
    await reload()
    detail.value = rows.value.find((row) => Number(row.id) === id) ?? detail.value
  }
}

async function detailAction(action: string, context: Record<string, unknown> = {}) {
  if (!detail.value) return
  acting.value = true
  try {
    await runAction(action, detail.value, context)
  } finally {
    acting.value = false
  }
}

async function submitCorrection() {
  const context: Record<string, unknown> = {}
  if (correctExp.value.trim() !== '') context['实验组样本数'] = Number(correctExp.value)
  if (correctTotal.value.trim() !== '') context['有效样本数'] = Number(correctTotal.value)
  await detailAction('办理旧告警', context)
}

async function confirmWithVerify() {
  const context: Record<string, unknown> = {}
  if (verifyVersion.value.trim()) context['计划版本'] = verifyVersion.value.trim()
  await detailAction('确认异常', context)
}

async function markFalsePositive() {
  await detailAction('标记误报', { reason: falseReason.value })
}

onMounted(reload)

watch(
  () => props.moduleKey,
  async () => {
    filters.value = {}
    banner.value = null
    showDetail.value = false
    detail.value = null
    showCreate.value = false
    await reload()
  },
)
</script>

<script setup lang="ts">
import { fetchEventSource } from '@microsoft/fetch-event-source'
import { Activity, ClipboardList, History, Plus, Send, Terminal } from '@lucide/vue'
import { NAlert, NButton, NCard, NCollapse, NCollapseItem, NEmpty, NInput, NModal, NSpin, NTag } from 'naive-ui'
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { diagnosisPath, notify } from '../navigation'
import { renderReportMarkdown } from '../reportMarkdown'
import { expireLogin } from '../router'

defineOptions({ name: 'DiagnosisView' })

interface ToolStep {
  call_id: string
  tool: string
  args: Record<string, unknown>
  status?: 'success' | 'error'
  summary?: string
}

interface Turn {
  message: string
  report: string
  tool_steps: ToolStep[]
  error: string | null
}

interface SessionSummary {
  thread_id: string
  title: string
  updated_at: string
}

const route = useRoute()
const router = useRouter()
const threadId = ref<string | null>(null)
const turns = ref<Turn[]>([])
const message = ref('')
const busy = ref(false)
const loading = ref(false)
const notice = ref('')
const toolSteps = computed(() => turns.value.flatMap(turn => turn.tool_steps))
const historyOpen = ref(false)
const historyLoading = ref(false)
const historyError = ref(false)
const historyItems = ref<SessionSummary[]>([])
const historyOffset = ref(0)
const historyHasMore = ref(false)
const historyPageSize = 20
const historyDate = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
let historyRequest: AbortController | undefined
let restoring: AbortController | undefined
let streaming: AbortController | undefined

async function loadHistory(offset: number) {
  historyRequest?.abort()
  const controller = new AbortController()
  historyRequest = controller
  historyLoading.value = true
  historyError.value = false
  try {
    const response = await fetch(`/api/v1/sessions?offset=${offset}&limit=${historyPageSize}`, {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]),
    })
    if (controller.signal.aborted) return
    if (response.status === 401) {
      expireLogin()
      return
    }
    if (!response.ok) throw new Error('Session history unavailable')
    const data = await response.json()
    if (controller.signal.aborted) return
    historyItems.value = data.items
    historyHasMore.value = data.has_more
    historyOffset.value = offset
  } catch {
    if (!controller.signal.aborted) historyError.value = true
  } finally {
    if (historyRequest === controller) {
      historyRequest = undefined
      historyLoading.value = false
    }
  }
}

watch(historyOpen, (open) => {
  if (open) {
    historyItems.value = []
    historyOffset.value = 0
    historyHasMore.value = false
    void loadHistory(0)
  } else historyRequest?.abort()
})

function openSession(id: string) {
  historyOpen.value = false
  if (id !== threadId.value) void router.push({ name: 'diagnosis', query: { thread_id: id } })
}

function setThread(id: string | null) {
  threadId.value = id
  const location = { name: 'diagnosis', query: id ? { thread_id: id } : {} }
  diagnosisPath.value = router.resolve(location).fullPath
  if (route.name === 'diagnosis') void router.replace(location)
}

async function restoreSession() {
  restoring?.abort()
  const id = threadId.value
  if (!id) {
    restoring = undefined
    loading.value = false
    return
  }
  const controller = new AbortController()
  restoring = controller
  loading.value = true
  notice.value = ''
  try {
    const response = await fetch(`/api/v1/sessions/${encodeURIComponent(id)}`, {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]),
    })
    if (controller.signal.aborted) return
    if (response.status === 401) {
      expireLogin()
      return
    }
    if (!response.ok) throw new Error('Session recovery failed')
    const data = await response.json()
    if (!controller.signal.aborted) turns.value = data.turns
  } catch {
    if (!controller.signal.aborted) notice.value = '无法恢复此会话。可以刷新重试或新建会话。'
  } finally {
    if (restoring === controller) {
      restoring = undefined
      loading.value = false
    }
  }
}

watch(() => [route.name, route.query.thread_id], () => {
  if (route.name !== 'diagnosis') return
  const id = typeof route.query.thread_id === 'string' ? route.query.thread_id : null
  if (id === threadId.value) return
  streaming?.abort()
  threadId.value = id
  turns.value = []
  message.value = ''
  notice.value = ''
  void restoreSession()
}, { immediate: true })

async function submit() {
  if (busy.value || loading.value || !message.value.trim()) return
  busy.value = true
  notice.value = ''
  turns.value.push({ message: message.value.trim(), report: '', tool_steps: [], error: null })
  const turn = turns.value[turns.value.length - 1]
  message.value = ''
  const controller = new AbortController()
  streaming = controller
  let done = false

  try {
    await fetchEventSource('/api/v1/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: turn.message, thread_id: threadId.value }),
      signal: controller.signal,
      openWhenHidden: true,
      async onopen(response) {
        if (response.status === 401) expireLogin()
        if (!response.ok || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
          throw new Error('Stream unavailable')
        }
      },
      onmessage(event) {
        if (!event.data || controller.signal.aborted) return
        const data = JSON.parse(event.data)
        switch (event.event) {
          case 'tool_start':
            turn.tool_steps.push(data)
            break
          case 'tool_end': {
            const index = turn.tool_steps.findIndex(step => step.call_id === data.call_id)
            if (index >= 0) turn.tool_steps[index] = data
            break
          }
          case 'token':
            turn.report += data.content
            break
          case 'error':
            turn.error = data.message
            break
          case 'done':
            setThread(data.thread_id)
            done = true
            break
        }
      },
      onerror(error) {
        throw error
      },
    })
    if (!done && !turn.error) turn.error = '连接已中断，未确认排查结果已保存。'
  } catch {
    turn.error = '排查连接失败，可以重试。'
  } finally {
    if (!controller.signal.aborted && (done || turn.error)) {
      notify(turn.error ? '排查遇到错误' : '排查报告已生成', Boolean(turn.error))
    }
    if (streaming === controller) {
      streaming = undefined
      busy.value = false
    }
  }
}

function newSession() {
  setThread(null)
  turns.value = []
  notice.value = ''
  message.value = ''
}

function refresh() {
  if (busy.value) return
  if (threadId.value) void restoreSession()
  else newSession()
}

onUnmounted(() => {
  streaming?.abort()
  restoring?.abort()
  historyRequest?.abort()
})
defineExpose({ refresh })
</script>

<template>
  <section class="page-stack">
    <div class="page-heading">
      <div><h1>排障工作台</h1><p>提交告警并查看取证过程和诊断报告。</p></div>
      <div class="diagnosis-actions">
        <NButton :disabled="busy || loading" @click="historyOpen = true">
          <template #icon><History :size="17" /></template>历史会话
        </NButton>
        <NButton type="primary" :disabled="busy || loading" @click="newSession">
          <template #icon><Plus :size="17" /></template>新建会话
        </NButton>
      </div>
    </div>
    <NModal v-model:show="historyOpen" preset="card" title="历史会话" :style="{ width: 'min(540px, calc(100vw - 32px))' }">
      <div v-if="historyLoading" class="loading-state" role="status"><NSpin size="small" />正在加载历史会话…</div>
      <NAlert v-else-if="historyError" type="error" role="alert">
        无法加载历史会话。<NButton text type="primary" @click="loadHistory(historyOffset)">重试</NButton>
      </NAlert>
      <NEmpty v-else-if="!historyItems.length" description="暂无历史会话" />
      <ul v-else class="history-list" aria-label="历史会话列表">
        <li v-for="item in historyItems" :key="item.thread_id">
          <NButton block quaternary :type="item.thread_id === threadId ? 'primary' : 'default'"
            :aria-current="item.thread_id === threadId ? 'true' : undefined" @click="openSession(item.thread_id)">
            <span class="history-title" :title="item.title">{{ item.title }}</span>
            <time class="muted" :datetime="item.updated_at">{{ historyDate.format(new Date(item.updated_at)) }}</time>
          </NButton>
        </li>
      </ul>
      <div v-if="historyOffset || historyHasMore" class="diagnosis-actions history-pagination">
        <NButton size="small" :disabled="historyLoading || !historyOffset" @click="loadHistory(historyOffset - historyPageSize)">上一页</NButton>
        <NButton size="small" :disabled="historyLoading || !historyHasMore" @click="loadHistory(historyOffset + historyPageSize)">下一页</NButton>
      </div>
    </NModal>
    <NAlert v-if="notice" type="error" :show-icon="false" role="alert">{{ notice }}</NAlert>
    <div class="diagnosis-grid">
      <NCard class="conversation-card" aria-label="排障会话">
        <template #header><span class="card-title"><Activity :size="18" />排障会话</span></template>
        <template #header-extra><NTag :type="busy ? 'info' : 'default'" :bordered="false" size="small" role="status">{{ busy ? '排查中' : '就绪' }}</NTag></template>
        <div class="conversation-body">
          <div v-if="loading" class="loading-state" role="status"><NSpin size="small" />正在恢复会话…</div>
          <NEmpty v-else-if="!turns.length" description="提交第一条告警" class="diagnosis-empty">
            <template #icon><Terminal :size="31" /></template>
            <template #extra><p>例如：Linux 主机上的 Nginx 服务启动失败，请帮我分析报错。</p></template>
          </NEmpty>
          <article v-for="(turn, index) in turns" :key="index" class="diagnosis-turn">
            <h2 class="diagnosis-message">{{ turn.message }}</h2>
            <NAlert v-if="turn.error" type="error" role="alert">{{ turn.error }}</NAlert>
            <div v-if="turn.report" class="markdown-report" v-html="renderReportMarkdown(turn.report)"></div>
          </article>
        </div>
        <form class="diagnosis-form" @submit.prevent="submit">
          <label for="diagnosis-message">告警描述或追问</label>
          <NInput v-model:value="message" type="textarea" :rows="3" :maxlength="4000"
            :input-props="{ id: 'diagnosis-message' }" placeholder="输入告警、报错日志或故障现象" />
          <div class="diagnosis-submit">
            <NButton type="primary" attr-type="submit" :loading="busy" :disabled="loading || !message.trim()">
              <template #icon><Send :size="15" /></template>提交排查
            </NButton>
          </div>
        </form>
      </NCard>

      <NCard class="evidence-card" aria-label="取证记录">
        <template #header><span class="card-title"><ClipboardList :size="18" />取证记录</span></template>
        <NEmpty v-if="!toolSteps.length" description="工具调用将在这里显示" size="small" class="evidence-empty" />
        <NCollapse v-else :default-expanded-names="toolSteps.map(step => step.call_id)">
          <NCollapseItem v-for="step in toolSteps" :key="step.call_id" :name="step.call_id">
            <template #header>
              <div class="tool-label">
                <code class="tool-name">{{ step.tool }}</code>
                <span v-if="step.summary" class="muted">{{ step.summary }}</span>
              </div>
            </template>
            <template #header-extra>
              <NTag :type="step.status === 'success' ? 'success' : step.status === 'error' ? 'error' : 'info'" size="small" :bordered="false">
                {{ step.status === 'success' ? '完成' : step.status === 'error' ? '失败' : '查询中' }}
              </NTag>
            </template>
            <pre>{{ JSON.stringify(step.args, null, 2) }}</pre>
          </NCollapseItem>
        </NCollapse>
      </NCard>
    </div>
  </section>
</template>

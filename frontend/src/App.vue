<script setup lang="ts">
import { fetchEventSource } from '@microsoft/fetch-event-source'
import MarkdownIt from 'markdown-it'
import { onMounted, ref } from 'vue'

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

const markdown = new MarkdownIt({ html: false })
const threadId = ref(new URLSearchParams(location.search).get('thread_id'))
const turns = ref<Turn[]>([])
const message = ref('')
const busy = ref(false)
const loading = ref(Boolean(threadId.value))
const notice = ref('')

function setThread(id: string | null) {
  threadId.value = id
  const url = new URL(location.href)
  if (id) url.searchParams.set('thread_id', id)
  else url.searchParams.delete('thread_id')
  history.replaceState(null, '', url)
}

onMounted(async () => {
  if (!threadId.value) return
  try {
    const response = await fetch(`/api/v1/sessions/${encodeURIComponent(threadId.value)}`, {
      signal: AbortSignal.timeout(10000),
    })
    if (!response.ok) throw new Error('Session recovery failed')
    turns.value = (await response.json()).turns
  } catch {
    notice.value = '无法恢复此会话。可以刷新重试或新建会话。'
  } finally {
    loading.value = false
  }
})

async function submit() {
  if (busy.value || loading.value || !message.value.trim()) return
  busy.value = true
  notice.value = ''
  turns.value.push({ message: message.value.trim(), report: '', tool_steps: [], error: null })
  const turn = turns.value[turns.value.length - 1]
  message.value = ''
  let done = false

  try {
    await fetchEventSource('/api/v1/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: turn.message, thread_id: threadId.value }),
      openWhenHidden: true,
      async onopen(response) {
        if (!response.ok || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
          throw new Error('Stream unavailable')
        }
      },
      onmessage(event) {
        if (!event.data) return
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
    busy.value = false
  }
}

function newSession() {
  setThread(null)
  turns.value = []
  notice.value = ''
  message.value = ''
}
</script>

<template>
  <main>
    <h1>OnCallPal 运维排障工作台</h1>
    <p>当前使用固定的 orders-demo Pod 事件样例。</p>
    <button type="button" :disabled="busy || loading" @click="newSession">新建会话</button>
    <p v-if="loading" role="status">正在恢复会话…</p>
    <p v-if="notice" role="alert">{{ notice }}</p>

    <article v-for="(turn, index) in turns" :key="index">
      <h2>{{ turn.message }}</h2>
      <details v-for="step in turn.tool_steps" :key="step.call_id" open>
        <summary>
          {{ step.tool }} · {{ step.status === 'success' ? '完成' : step.status === 'error' ? '失败' : '查询中' }}
        </summary>
        <pre>{{ JSON.stringify(step.args, null, 2) }}</pre>
        <p v-if="step.summary">{{ step.summary }}</p>
      </details>
      <p v-if="turn.error" role="alert">{{ turn.error }}</p>
      <div v-if="turn.report" v-html="markdown.render(turn.report)"></div>
    </article>

    <form @submit.prevent="submit">
      <label for="message">告警描述或追问</label>
      <textarea
        id="message"
        v-model="message"
        rows="3"
        maxlength="4000"
        placeholder="例如：demo 命名空间的 orders-demo Pod 反复重启"
        required
      ></textarea>
      <button :disabled="busy || loading || !message.trim()">
        {{ busy ? '排查中…' : '提交' }}
      </button>
    </form>
  </main>
</template>

<style scoped>
main { max-width: 48rem; margin: 2rem auto; padding: 0 1rem; font-family: system-ui, sans-serif; }
article { border-bottom: 1px solid #d4d4d8; padding: 0.75rem 0; overflow-wrap: anywhere; }
form { display: grid; gap: 0.5rem; margin-top: 1.5rem; }
button { justify-self: start; }
textarea { font: inherit; }
</style>

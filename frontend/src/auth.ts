import { shallowRef } from 'vue'

export interface Account {
  id: number
  username: string
  role: 'admin' | 'operator'
}

export const account = shallowRef<Account | null>(null)
export const authError = shallowRef('')
let checked = false

export async function checkLogin() {
  if (checked) return
  try {
    const response = await fetch('/api/v1/auth/me', { signal: AbortSignal.timeout(10000) })
    if (response.ok) account.value = await response.json()
    else if (response.status !== 401) authError.value = '无法检查登录状态，请稍后重试。'
  } catch {
    authError.value = '无法连接后端，请稍后重试。'
  } finally {
    checked = true
  }
}

export async function login(username: string, password: string) {
  const response = await fetch('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: username.trim(), password }),
    signal: AbortSignal.timeout(10000),
  })
  if (!response.ok) {
    const result = await response.json().catch(() => ({}))
    throw new Error(typeof result.detail === 'string' ? result.detail : '登录失败，请稍后重试。')
  }
  account.value = await response.json()
  authError.value = ''
}

export async function logout() {
  const response = await fetch('/api/v1/auth/logout', {
    method: 'POST', signal: AbortSignal.timeout(10000),
  })
  if (!response.ok) throw new Error('退出失败，请稍后重试。')
  account.value = null
  authError.value = ''
}

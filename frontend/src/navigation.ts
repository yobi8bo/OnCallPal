import { ref } from 'vue'

export const pages = {
  diagnosis: { path: '/', title: '排障工作台', section: '运维中心', admin: false },
  users: { path: '/admin/users', title: '用户管理', section: '系统管理', admin: true },
  profile: { path: '/profile', title: '个人中心', section: '系统管理', admin: false },
} as const

export type PageName = keyof typeof pages
export function isPage(value: unknown): value is PageName {
  return typeof value === 'string' && Object.hasOwn(pages, value)
}

export const diagnosisPath = ref('/')
export const notifications = ref<{ id: number; title: string; time: string; error: boolean }[]>([])
export const unread = ref(0)
let notificationId = 0

export function notify(title: string, error = false) {
  notifications.value = [
    { id: ++notificationId, title, time: new Date().toLocaleTimeString('zh-CN'), error },
    ...notifications.value,
  ].slice(0, 10)
  unread.value++
}

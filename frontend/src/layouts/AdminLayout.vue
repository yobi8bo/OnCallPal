<script setup lang="ts">
import {
  Activity, Bell, ChevronDown, ChevronsUpDown, House, Maximize, Menu, Minimize,
  Moon, PanelLeftClose, RefreshCw, Search, Settings, Sun, UserRound, UsersRound, X,
} from '@lucide/vue'
import {
  NAlert, NAvatar, NBadge, NBreadcrumb, NBreadcrumbItem, NButton, NDropdown, NEmpty,
  NInput, NMenu, NModal, NPopover, NTag,
} from 'naive-ui'
import type { InputInst } from 'naive-ui'
import { computed, h, inject, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import type { Component, Ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { account, logout } from '../auth'
import { diagnosisPath, isPage, notifications, pages, unread } from '../navigation'
import type { PageName } from '../navigation'

const route = useRoute()
const router = useRouter()
const dark = inject<Ref<boolean>>('dark-theme', ref(false))
const collapsed = ref(localStorage.getItem('oncallpal:sidebar') === 'collapsed')
const mobileOpen = ref(false)
const searchOpen = ref(false)
const search = ref('')
const searchInput = ref<InputInst | null>(null)
const fullscreen = ref(false)
const notificationsOpen = ref(false)
const fullscreenEnabled = document.fullscreenEnabled
const notice = ref('')
const content = ref<HTMLElement | null>(null)
const activePage = ref<{ refresh?: () => void } | null>(null)
const current = computed<PageName>(() => isPage(route.name) ? route.name : 'diagnosis')
const icons = { diagnosis: Activity, users: UsersRound, profile: UserRound }
const visiblePages = computed(() => (Object.keys(pages) as PageName[]).filter(canOpen))
const searchResults = computed(() => visiblePages.value.filter(name => {
  const needle = search.value.trim().toLocaleLowerCase()
  return `${pages[name].title} ${pages[name].section} ${name}`.toLocaleLowerCase().includes(needle)
}))

function canOpen(name: PageName) {
  return !pages[name].admin || account.value?.role === 'admin'
}

interface Tab { name: PageName; path: string }
const tabsKey = `oncallpal:tabs:${account.value?.id}`
const tabs = ref<Tab[]>([{ name: 'diagnosis', path: '/' }])
diagnosisPath.value = '/'
try {
  const saved: unknown = JSON.parse(sessionStorage.getItem(tabsKey) || '[]')
  if (Array.isArray(saved)) {
    for (const tab of saved) {
      if (!isPage(tab?.name) || !canOpen(tab.name) || typeof tab.path !== 'string') continue
      const target = router.resolve(tab.path)
      if (target.name !== tab.name) continue
      if (tab.name === 'diagnosis') diagnosisPath.value = target.fullPath
      else if (!tabs.value.some(item => item.name === tab.name)) tabs.value.push({ name: tab.name, path: target.fullPath })
    }
  }
} catch {
  // A malformed stored tab list can be rebuilt from the current route.
}

watch(() => route.fullPath, (path) => {
  if (!isPage(route.name)) return
  if (route.name === 'diagnosis') diagnosisPath.value = path
  else {
    const tab = tabs.value.find(item => item.name === route.name)
    if (tab) tab.path = path
    else tabs.value.push({ name: route.name, path })
  }
  mobileOpen.value = false
}, { immediate: true })

watch(current, () => {
  content.value?.scrollTo(0, 0)
  void nextTick(() => document.querySelector('.route-tab.is-active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' }))
})
watch([tabs, diagnosisPath], () => {
  sessionStorage.setItem(tabsKey, JSON.stringify([
    { name: 'diagnosis', path: diagnosisPath.value }, ...tabs.value.slice(1),
  ]))
}, { deep: true, immediate: true })
watch(visiblePages, names => {
  tabs.value = tabs.value.filter(tab => names.includes(tab.name))
  if (!names.includes(current.value)) openPage('diagnosis')
})
watch(notificationsOpen, open => { if (open) unread.value = 0 })
watch(collapsed, value => localStorage.setItem('oncallpal:sidebar', value ? 'collapsed' : 'expanded'))

function icon(component: Component) {
  return () => h(component, { size: 18, strokeWidth: 1.85 })
}

function item(name: PageName) {
  return { key: name, label: pages[name].title, icon: icon(icons[name]) }
}

const menu = computed(() => [
  { key: 'operations', label: '运维中心', icon: icon(Activity), children: [item('diagnosis')] },
  { key: 'system', label: '系统管理', icon: icon(Settings), children: visiblePages.value.filter(name => name !== 'diagnosis').map(item) },
])

function openPage(name: PageName) {
  if (!canOpen(name)) return
  const target = name === 'diagnosis' ? diagnosisPath.value : tabs.value.find(tab => tab.name === name)?.path ?? pages[name].path
  void router.push(target)
  mobileOpen.value = false
  searchOpen.value = false
}

function closeTab(name: PageName) {
  if (name === 'diagnosis') return
  const index = tabs.value.findIndex(tab => tab.name === name)
  if (index < 1) return
  const next = tabs.value[index - 1]
  tabs.value.splice(index, 1)
  if (current.value === name) openPage(next.name)
}

const tabActions = computed(() => [
  { key: 'refresh', label: '刷新当前标签' },
  { key: 'close', label: '关闭当前标签', disabled: current.value === 'diagnosis' },
  { key: 'others', label: '关闭其他标签', disabled: tabs.value.length <= (current.value === 'diagnosis' ? 1 : 2) },
  { key: 'all', label: '关闭全部标签', disabled: tabs.value.length === 1 },
])

function tabAction(key: string) {
  if (key === 'refresh') activePage.value?.refresh?.()
  else if (key === 'close') closeTab(current.value)
  else {
    const keep = key === 'others' ? current.value : 'diagnosis'
    tabs.value = tabs.value.filter(tab => tab.name === 'diagnosis' || tab.name === keep)
    if (key === 'all') openPage('diagnosis')
  }
}

function toggleSidebar() {
  if (matchMedia('(max-width: 760px)').matches) mobileOpen.value = !mobileOpen.value
  else collapsed.value = !collapsed.value
}

function openSearch() {
  search.value = ''
  searchOpen.value = true
}

function keyboard(event: KeyboardEvent) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    openSearch()
  }
  if (event.key === 'Escape') mobileOpen.value = false
}

function syncFullscreen() {
  fullscreen.value = Boolean(document.fullscreenElement)
}

async function toggleFullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await document.documentElement.requestFullscreen()
    notice.value = ''
  } catch {
    notice.value = '当前浏览器无法切换全屏。'
  }
}

async function userAction(key: string) {
  if (key === 'profile') openPage('profile')
  else {
    try {
      await logout()
      notifications.value = []
      unread.value = 0
      await router.replace({ name: 'login' })
    } catch {
      notice.value = '退出登录失败，请稍后重试。'
    }
  }
}

onMounted(() => {
  window.addEventListener('keydown', keyboard)
  document.addEventListener('fullscreenchange', syncFullscreen)
  syncFullscreen()
})
onUnmounted(() => {
  window.removeEventListener('keydown', keyboard)
  document.removeEventListener('fullscreenchange', syncFullscreen)
  notifications.value = []
  unread.value = 0
})
</script>

<template>
  <div class="admin-shell" :class="{ 'sidebar-collapsed': collapsed, 'sidebar-mobile-open': mobileOpen }">
    <button v-if="mobileOpen" class="sidebar-backdrop" type="button" aria-label="关闭侧边栏" @click="mobileOpen = false"></button>
    <aside id="admin-sidebar" class="admin-sidebar" aria-label="主导航">
      <button class="brand-lockup sidebar-brand" type="button" aria-label="OnCallPal 首页" @click="openPage('diagnosis')">
        <span class="brand-icon"><Activity :size="21" /></span><span class="brand-name">OnCallPal</span>
      </button>
      <nav class="sidebar-menu" aria-label="平台功能">
        <NMenu :value="current" :options="menu" :collapsed="collapsed && !mobileOpen" :collapsed-width="64"
          :collapsed-icon-size="20" :indent="19" :default-expanded-keys="['operations', 'system']"
          @update:value="name => isPage(name) && openPage(name)" />
      </nav>
    </aside>

    <div class="admin-body">
      <header class="admin-header">
        <div class="header-start">
          <NButton quaternary circle aria-label="切换侧边栏" title="切换侧边栏" aria-controls="admin-sidebar" @click="toggleSidebar">
            <template #icon><Menu v-if="collapsed" :size="19" /><PanelLeftClose v-else :size="19" /></template>
          </NButton>
          <NBreadcrumb class="breadcrumbs">
            <NBreadcrumbItem>{{ pages[current].section }}</NBreadcrumbItem>
            <NBreadcrumbItem>{{ pages[current].title }}</NBreadcrumbItem>
          </NBreadcrumb>
        </div>
        <div class="header-actions">
          <NButton quaternary class="search-trigger" aria-label="搜索页面" title="搜索页面（Ctrl / ⌘ + K）" @click="openSearch">
            <template #icon><Search :size="17" /></template><span>搜索页面</span><kbd>Ctrl K</kbd>
          </NButton>
          <NButton quaternary circle class="fullscreen-control" :disabled="!fullscreenEnabled"
            :aria-label="fullscreen ? '退出全屏' : '全屏'" :title="fullscreen ? '退出全屏' : '全屏'" @click="toggleFullscreen">
            <template #icon><Minimize v-if="fullscreen" :size="17" /><Maximize v-else :size="17" /></template>
          </NButton>
          <NButton quaternary circle :aria-label="dark ? '浅色主题' : '深色主题'" :title="dark ? '浅色主题' : '深色主题'" @click="dark = !dark">
            <template #icon><Sun v-if="dark" :size="18" /><Moon v-else :size="17" /></template>
          </NButton>
          <NPopover v-model:show="notificationsOpen" trigger="click" placement="bottom-end">
            <template #trigger>
              <NButton quaternary circle aria-label="消息通知" title="消息通知">
                <template #icon><NBadge :value="unread" :max="9" :show="unread > 0" :offset="[1, 1]"><Bell :size="18" /></NBadge></template>
              </NButton>
            </template>
            <section class="notification-list">
              <h2>消息通知</h2>
              <NEmpty v-if="!notifications.length" description="暂无通知" size="small" />
              <ul v-else>
                <li v-for="entry in notifications" :key="entry.id">
                  <span :class="{ 'notification-error': entry.error }">{{ entry.title }}</span><time>{{ entry.time }}</time>
                </li>
              </ul>
            </section>
          </NPopover>
          <NDropdown trigger="click" :options="[{ key: 'profile', label: '个人中心' }, { key: 'logout', label: '退出登录' }]" @select="userAction">
            <NButton quaternary aria-label="账号菜单" class="account-trigger">
              <NAvatar round :size="27" class="account-avatar">{{ account?.username.slice(0, 1).toUpperCase() }}</NAvatar>
              <span class="account-name">{{ account?.username }}</span><ChevronDown :size="14" />
            </NButton>
          </NDropdown>
        </div>
      </header>

      <div class="tabs-bar">
        <nav class="route-tabs" aria-label="已打开页面">
          <div v-for="tab in tabs" :key="tab.name" class="route-tab" :class="{ 'is-active': tab.name === current }">
            <button type="button" class="tab-link" :aria-current="tab.name === current ? 'page' : undefined" @click="openPage(tab.name)">
              <House v-if="tab.name === 'diagnosis'" :size="14" />{{ pages[tab.name].title }}
            </button>
            <button v-if="tab.name !== 'diagnosis'" type="button" class="tab-close" :aria-label="`关闭${pages[tab.name].title}`" @click="closeTab(tab.name)"><X :size="13" /></button>
          </div>
        </nav>
        <div class="tab-tools">
          <NButton quaternary circle size="small" title="刷新当前标签" aria-label="刷新当前标签" @click="tabAction('refresh')">
            <template #icon><RefreshCw :size="15" /></template>
          </NButton>
          <NDropdown trigger="click" :options="tabActions" @select="tabAction">
            <NButton quaternary circle size="small" title="标签操作" aria-label="标签操作">
              <template #icon><ChevronsUpDown :size="16" /></template>
            </NButton>
          </NDropdown>
        </div>
      </div>

      <main ref="content" class="admin-content" id="main-content">
        <NAlert v-if="notice" type="error" class="shell-notice" closable @close="notice = ''">{{ notice }}</NAlert>
        <RouterView v-slot="{ Component, route: pageRoute }">
          <KeepAlive include="DiagnosisView">
            <component :is="Component" v-if="Component" :key="String(pageRoute.name)" ref="activePage" />
          </KeepAlive>
        </RouterView>
      </main>
    </div>

    <NModal v-model:show="searchOpen" preset="card" title="搜索页面" class="search-modal" @after-enter="searchInput?.focus()" :style="{ width: 'min(500px, calc(100vw - 32px))' }">
      <NInput ref="searchInput" v-model:value="search" placeholder="输入页面名称" :input-props="{ 'aria-label': '输入页面名称' }" clearable
        @keydown.enter="searchResults[0] && openPage(searchResults[0])">
        <template #prefix><Search :size="16" /></template>
      </NInput>
      <div class="search-results">
        <NButton v-for="name in searchResults" :key="name" quaternary block @click="openPage(name)">
          <component :is="icons[name]" :size="16" /><span>{{ pages[name].title }}</span><NTag size="small" :bordered="false">{{ pages[name].section }}</NTag>
        </NButton>
        <NEmpty v-if="!searchResults.length" description="没有匹配的页面" size="small" />
      </div>
    </NModal>
  </div>
</template>

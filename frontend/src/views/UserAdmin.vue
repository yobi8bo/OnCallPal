<script setup lang="ts">
import { Plus, Search, UsersRound } from '@lucide/vue'
import {
  NAlert, NButton, NCard, NDataTable, NForm, NFormItem, NInput, NModal, NSelect, NSwitch, NTag,
} from 'naive-ui'
import type { DataTableColumns } from 'naive-ui'
import { computed, h, onMounted, ref } from 'vue'
import { account } from '../auth'
import { notify } from '../navigation'
import { expireLogin } from '../router'

type Role = 'admin' | 'operator'
interface User {
  id: number
  username: string
  role: Role
  enabled: boolean
}

const users = ref<User[]>([])
const busy = ref(false)
const error = ref('')
const dialogError = ref('')
const editor = ref<'create' | 'edit' | null>(null)
const draft = ref({ id: 0, username: '', password: '', role: 'operator' as Role, enabled: true })
const keyword = ref('')
const roleFilter = ref<Role | null>(null)
const enabledFilter = ref<string | null>(null)
const page = ref(1)
const roles = [{ label: '管理员', value: 'admin' }, { label: '值班员', value: 'operator' }]
const statusOptions = [{ label: '已启用', value: 'enabled' }, { label: '已停用', value: 'disabled' }]
const filtered = computed(() => users.value.filter(user =>
  user.username.toLocaleLowerCase().includes(keyword.value.trim().toLocaleLowerCase())
  && (!roleFilter.value || user.role === roleFilter.value)
  && (!enabledFilter.value || user.enabled === (enabledFilter.value === 'enabled')),
))
const columns: DataTableColumns<User> = [
  { title: '用户名', key: 'username', ellipsis: { tooltip: true } },
  { title: '角色', key: 'role', width: 106, render: user => h(NTag, {
    size: 'small', bordered: false, type: user.role === 'admin' ? 'info' : 'default',
  }, { default: () => user.role === 'admin' ? '管理员' : '值班员' }) },
  { title: '状态', key: 'enabled', width: 104, render: user => h(NTag, {
    size: 'small', bordered: false, type: user.enabled ? 'success' : 'default',
  }, { default: () => user.enabled ? '已启用' : '已停用' }) },
  { title: '操作', key: 'actions', width: 92, render: user => user.id === account.value?.id
    ? h('span', { class: 'muted' }, '当前账号')
    : h(NButton, { text: true, type: 'primary', disabled: busy.value, onClick: () => openEditor(user) }, { default: () => '编辑' }) },
]

function resetFilters() {
  keyword.value = ''
  roleFilter.value = null
  enabledFilter.value = null
  page.value = 1
}

async function request(path = '', options: RequestInit = {}) {
  const response = await fetch('/api/v1/admin/users' + path, {
    ...options,
    signal: AbortSignal.timeout(12000),
  })
  if (response.status === 401) expireLogin()
  if (!response.ok) {
    const result = await response.json().catch(() => ({}))
    throw new Error(typeof result.detail === 'string' ? result.detail : '请求失败，请稍后重试。')
  }
  return response.json()
}

async function refresh() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    users.value = await request()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法加载账号。'
  } finally {
    busy.value = false
  }
}

function openEditor(user?: User) {
  draft.value = user ? { ...user, password: '' } : { id: 0, username: '', password: '', role: 'operator', enabled: true }
  dialogError.value = ''
  editor.value = user ? 'edit' : 'create'
}

function closeEditor() {
  if (busy.value) return
  editor.value = null
  draft.value.password = ''
}

async function save() {
  if (busy.value || !editor.value) return
  const { id, username, password, role, enabled } = draft.value
  const creating = editor.value === 'create'
  if (creating && (!username.trim() || Array.from(password).length < 8)) {
    dialogError.value = '请输入用户名和至少 8 位的初始密码。'
    return
  }
  busy.value = true
  dialogError.value = ''
  try {
    const user: User = await request(creating ? '' : `/${id}`, {
      method: creating ? 'POST' : 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(creating ? { username: username.trim(), password, role } : { role, enabled }),
    })
    if (creating) users.value.push(user)
    else users.value = users.value.map(item => item.id === user.id ? user : item)
    editor.value = null
    draft.value.password = ''
    notify(creating ? '账号已创建' : '账号权限已更新')
  } catch (cause) {
    dialogError.value = cause instanceof Error ? cause.message : '无法保存账号。'
  } finally {
    busy.value = false
  }
}

onMounted(refresh)
defineExpose({ refresh })
</script>

<template>
  <section class="page-stack">
    <div class="page-heading"><div><h1>用户管理</h1><p>管理平台账号、角色和登录状态。</p></div></div>

    <NCard size="small" class="filter-card">
      <form class="filter-form" @submit.prevent="page = 1">
        <div class="filter-field">
          <label for="user-search">用户名</label>
          <NInput v-model:value="keyword" :input-props="{ id: 'user-search' }" placeholder="输入用户名" clearable @update:value="page = 1">
            <template #prefix><Search :size="15" /></template>
          </NInput>
        </div>
        <div class="filter-field">
          <span id="role-filter">角色</span>
          <NSelect v-model:value="roleFilter" :options="roles" placeholder="全部角色" aria-labelledby="role-filter" clearable @update:value="page = 1" />
        </div>
        <div class="filter-field">
          <span id="status-filter">状态</span>
          <NSelect v-model:value="enabledFilter" :options="statusOptions" placeholder="全部状态" aria-labelledby="status-filter" clearable @update:value="page = 1" />
        </div>
        <NButton @click="resetFilters">重置</NButton>
      </form>
    </NCard>

    <NAlert v-if="error" type="error" role="alert">{{ error }}</NAlert>
    <NCard class="users-card">
      <template #header><span class="card-title"><UsersRound :size="18" />用户列表</span></template>
      <template #header-extra>
        <NButton type="primary" :disabled="busy" @click="openEditor()"><template #icon><Plus :size="17" /></template>创建账号</NButton>
      </template>
      <NDataTable :columns="columns" :data="filtered" :loading="busy && !editor" :row-key="user => user.id"
        :pagination="{ page, pageSize: 10, onUpdatePage: value => page = value }"
        :scroll-x="510" :bordered="false" />
    </NCard>

    <NModal :show="!!editor" preset="card" :title="editor === 'create' ? '创建账号' : '编辑账号'"
      :style="{ width: 'min(480px, calc(100vw - 32px))' }" :mask-closable="!busy" @update:show="show => { if (!show) closeEditor() }">
      <NForm @submit.prevent="save">
        <NFormItem label="用户名" label-for="editor-name">
          <NInput v-model:value="draft.username" :disabled="editor === 'edit'" :maxlength="128" :input-props="{ id: 'editor-name' }" />
        </NFormItem>
        <NFormItem v-if="editor === 'create'" label="初始密码（至少 8 位）" label-for="editor-password">
          <NInput v-model:value="draft.password" type="password" show-password-on="click" :maxlength="512"
            :input-props="{ id: 'editor-password', autocomplete: 'new-password', minlength: 8 }" />
        </NFormItem>
        <NFormItem label="角色">
          <NSelect v-model:value="draft.role" :options="roles" aria-label="角色" />
        </NFormItem>
        <NFormItem v-if="editor === 'edit'" label="允许登录">
          <NSwitch v-model:value="draft.enabled" aria-label="允许登录" />
        </NFormItem>
        <NAlert v-if="dialogError" type="error" role="alert">{{ dialogError }}</NAlert>
        <div class="dialog-actions">
          <NButton :disabled="busy" @click="closeEditor">取消</NButton>
          <NButton type="primary" attr-type="submit" :loading="busy">{{ editor === 'create' ? '创建' : '保存' }}</NButton>
        </div>
      </NForm>
    </NModal>
  </section>
</template>

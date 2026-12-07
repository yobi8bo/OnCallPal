<script setup lang="ts">
import { NAlert, NAvatar, NCard, NDescriptions, NDescriptionsItem, NTag } from 'naive-ui'
import { ref } from 'vue'
import { account } from '../auth'
import { expireLogin } from '../router'

const error = ref('')
async function refresh() {
  error.value = ''
  try {
    const response = await fetch('/api/v1/auth/me', { signal: AbortSignal.timeout(10000) })
    if (response.status === 401) expireLogin()
    else if (response.ok) account.value = await response.json()
    else error.value = '无法刷新账号信息。'
  } catch {
    error.value = '无法刷新账号信息。'
  }
}
defineExpose({ refresh })
</script>

<template>
  <section v-if="account" class="page-stack">
    <div class="page-heading"><h1>个人中心</h1></div>
    <NAlert v-if="error" type="error">{{ error }}</NAlert>
    <NCard title="账号信息">
      <NDescriptions label-placement="left" :column="1">
        <NDescriptionsItem label="头像"><NAvatar round :size="42">{{ account.username.slice(0, 1).toUpperCase() }}</NAvatar></NDescriptionsItem>
        <NDescriptionsItem label="用户名">{{ account.username }}</NDescriptionsItem>
        <NDescriptionsItem label="角色"><NTag :type="account.role === 'admin' ? 'info' : 'default'" size="small">{{ account.role === 'admin' ? '管理员' : '值班员' }}</NTag></NDescriptionsItem>
      </NDescriptions>
    </NCard>
  </section>
</template>

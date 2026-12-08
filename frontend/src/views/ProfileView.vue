<script setup lang="ts">
import { NAlert, NAvatar, NButton, NCard, NDescriptions, NDescriptionsItem, NForm, NFormItem, NInput, NTag } from 'naive-ui'
import { computed, ref } from 'vue'
import { account } from '../auth'
import { expireLogin } from '../router'

const error = ref('')
const currentPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const passwordError = ref('')
const passwordChanged = ref(false)
const savingPassword = ref(false)
const passwordsMismatch = computed(() => Boolean(confirmPassword.value) && newPassword.value !== confirmPassword.value)
const canSavePassword = computed(() =>
  Boolean(currentPassword.value && newPassword.value && confirmPassword.value) && !passwordsMismatch.value,
)

async function changePassword() {
  if (savingPassword.value || !canSavePassword.value) return
  passwordError.value = ''
  passwordChanged.value = false
  if ([...newPassword.value].length < 8) {
    passwordError.value = '新密码至少需要 8 个字符。'
    return
  }
  savingPassword.value = true
  try {
    const response = await fetch('/api/v1/auth/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        current_password: currentPassword.value,
        new_password: newPassword.value,
        confirm_password: confirmPassword.value,
      }),
      signal: AbortSignal.timeout(10000),
    })
    if (response.status === 401) {
      expireLogin()
    } else if (response.ok) {
      currentPassword.value = ''
      newPassword.value = ''
      confirmPassword.value = ''
      passwordChanged.value = true
    } else {
      const result = await response.json().catch(() => ({}))
      passwordError.value = typeof result.detail === 'string' ? result.detail : '密码修改失败，请稍后重试。'
    }
  } catch {
    passwordError.value = '无法确认密码是否已修改，请稍后重试。'
  } finally {
    savingPassword.value = false
  }
}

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
    <NCard title="修改密码">
      <NForm class="password-form" :disabled="savingPassword" @submit.prevent="changePassword">
        <NFormItem label="原密码" :label-props="{ for: 'current-password' }">
          <NInput v-model:value="currentPassword" type="password" show-password-on="click"
            :input-props="{ id: 'current-password', autocomplete: 'current-password', maxlength: 512 }" />
        </NFormItem>
        <NFormItem label="新密码（至少 8 个字符）" :label-props="{ for: 'new-password' }">
          <NInput v-model:value="newPassword" type="password" show-password-on="click"
            :input-props="{ id: 'new-password', autocomplete: 'new-password', maxlength: 512 }" />
        </NFormItem>
        <NFormItem label="确认新密码" :label-props="{ for: 'confirm-password' }"
          :validation-status="passwordsMismatch ? 'error' : undefined">
          <NInput v-model:value="confirmPassword" type="password" show-password-on="click"
            :input-props="{
              id: 'confirm-password', autocomplete: 'new-password', maxlength: 512,
              'aria-invalid': passwordsMismatch, 'aria-describedby': 'confirm-password-feedback',
            }" />
          <template #feedback>
            <span id="confirm-password-feedback" role="status">{{ passwordsMismatch ? '两次输入的新密码不一致。' : '' }}</span>
          </template>
        </NFormItem>
        <NAlert v-if="passwordError" type="error" role="alert">{{ passwordError }}</NAlert>
        <NAlert v-else-if="passwordChanged" type="success" role="status">密码已修改，其他登录会话已退出。</NAlert>
        <NButton type="primary" attr-type="submit" :loading="savingPassword"
          :disabled="!canSavePassword">保存密码</NButton>
      </NForm>
    </NCard>
  </section>
</template>

<style scoped>
.password-form { max-width: 460px; }
.password-form :deep(.n-alert) { margin-bottom: 12px; }
</style>

<script setup lang="ts">
import { Activity, KeyRound, UserRound } from '@lucide/vue'
import { NAlert, NButton, NCard, NForm, NFormItem, NInput } from 'naive-ui'
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { authError, login } from '../auth'

const route = useRoute()
const router = useRouter()
const username = ref('')
const password = ref('')
const pending = ref(false)

async function submit() {
  if (pending.value || !username.value.trim() || !password.value) return
  pending.value = true
  authError.value = ''
  try {
    await login(username.value, password.value)
    const redirect = route.query.redirect
    await router.replace(typeof redirect === 'string' && /^\/(?![\/\\])/.test(redirect) ? redirect : '/')
  } catch (error) {
    authError.value = error instanceof Error ? error.message : '登录失败，请稍后重试。'
  } finally {
    password.value = ''
    pending.value = false
  }
}
</script>

<template>
  <main class="login-layout">
    <section class="login-brand">
      <div class="brand-lockup"><span class="brand-icon"><Activity :size="21" /></span> OnCallPal</div>
      <div class="login-intro">
        <h1>运维管理平台</h1>
        <p>排查故障、查看现场证据与管理平台账号。</p>
      </div>
    </section>
    <section class="login-form-side" aria-labelledby="login-heading">
      <NCard class="login-card">
        <h2 id="login-heading">登录工作台</h2>
        <NForm class="login-form" @submit.prevent="submit">
          <NFormItem label="用户名" label-for="username">
            <NInput v-model:value="username" :input-props="{ id: 'username', autocomplete: 'username', maxlength: 128 }" size="large">
              <template #prefix><UserRound :size="16" /></template>
            </NInput>
          </NFormItem>
          <NFormItem label="密码" label-for="password">
            <NInput v-model:value="password" type="password" show-password-on="click" size="large"
              :input-props="{ id: 'password', autocomplete: 'current-password', maxlength: 512 }">
              <template #prefix><KeyRound :size="16" /></template>
            </NInput>
          </NFormItem>
          <NAlert v-if="authError" type="error" :show-icon="false" role="alert">{{ authError }}</NAlert>
          <NButton type="primary" size="large" attr-type="submit" block :loading="pending"
            :disabled="!username.trim() || !password">登录</NButton>
        </NForm>
      </NCard>
    </section>
  </main>
</template>

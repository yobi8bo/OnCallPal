<script setup lang="ts">
import { dateZhCN, darkTheme, NConfigProvider, NGlobalStyle, zhCN } from 'naive-ui'
import type { GlobalThemeOverrides } from 'naive-ui'
import { computed, provide, ref, watch } from 'vue'

const dark = ref(localStorage.getItem('oncallpal:theme') === 'dark')
provide('dark-theme', dark)
watch(dark, value => localStorage.setItem('oncallpal:theme', value ? 'dark' : 'light'))

const theme = computed<GlobalThemeOverrides>(() => ({
  common: {
    primaryColor: dark.value ? '#82a9ff' : '#3565e8',
    primaryColorHover: dark.value ? '#a2bfff' : '#4b76ee',
    primaryColorPressed: dark.value ? '#6b95f4' : '#2955ce',
    primaryColorSuppl: dark.value ? '#82a9ff' : '#3565e8',
    borderRadius: '6px',
    fontFamily: 'Inter, "PingFang SC", "Microsoft YaHei", system-ui, sans-serif',
  },
  Card: { borderRadius: '8px', paddingMedium: '16px' },
}))
</script>

<template>
  <NConfigProvider :theme="dark ? darkTheme : null" :theme-overrides="theme" :locale="zhCN" :date-locale="dateZhCN">
    <NGlobalStyle />
    <div class="app-frame" :class="{ 'theme-dark': dark }">
      <RouterView />
    </div>
  </NConfigProvider>
</template>

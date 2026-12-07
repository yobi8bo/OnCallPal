import { createRouter, createWebHistory } from 'vue-router'
import { account, authError, checkLogin } from './auth'
import { isPage, pages } from './navigation'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('./views/LoginView.vue') },
    {
      path: '/',
      component: () => import('./layouts/AdminLayout.vue'),
      children: [
        { path: '', name: 'diagnosis', component: () => import('./views/DiagnosisView.vue') },
        { path: 'admin/users', name: 'users', component: () => import('./views/UserAdmin.vue') },
        { path: 'profile', name: 'profile', component: () => import('./views/ProfileView.vue') },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  await checkLogin()
  if (!account.value && to.name !== 'login') return { name: 'login', query: { redirect: to.fullPath } }
  if (account.value && to.name === 'login') return { name: 'diagnosis' }
  if (isPage(to.name) && pages[to.name].admin && account.value?.role !== 'admin') return { name: 'diagnosis' }
})

router.afterEach((to) => {
  document.title = isPage(to.name) ? `${pages[to.name].title} · OnCallPal` : '登录 · OnCallPal'
})

export function expireLogin() {
  const redirect = router.currentRoute.value.fullPath
  account.value = null
  authError.value = '登录已过期，请重新登录。'
  void router.replace({ name: 'login', query: { redirect } })
}

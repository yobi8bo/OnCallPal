import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router'
import './workbench.css'

createApp(App).use(router).mount('#app')

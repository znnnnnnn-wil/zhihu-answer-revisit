import { defineConfig } from 'wxt';

export default defineConfig({
  modules: ['@wxt-dev/module-vue'],
  manifest: {
    name: '知乎旧答案回访',
    description: '检查知乎教程中的版本变化，在受影响的原文旁显示提醒。',
    permissions: ['sidePanel', 'storage'],
    host_permissions: ['http://127.0.0.1/*', 'https://www.zhihu.com/*', 'https://zhuanlan.zhihu.com/*'],
    optional_host_permissions: ['https://*/*', 'http://localhost/*'],
    action: { default_title: '打开旧答案回访' },
  },
});

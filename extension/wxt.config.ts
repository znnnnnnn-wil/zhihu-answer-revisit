import { defineConfig } from 'wxt';

export default defineConfig({
  modules: ['@wxt-dev/module-vue'],
  manifest: {
    name: '知乎旧答案回访',
    description: '在知乎原文旁核对教程版本变化和已有勘误。',
    permissions: ['sidePanel', 'storage'],
    host_permissions: ['http://127.0.0.1/*', 'https://www.zhihu.com/*', 'https://zhuanlan.zhihu.com/*'],
    optional_host_permissions: ['https://*/*', 'http://localhost/*'],
    action: { default_title: '打开旧答案回访' },
  },
});

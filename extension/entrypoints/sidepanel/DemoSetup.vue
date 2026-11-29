<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { browser } from 'wxt/browser';
import { BACKEND_URL_KEY, backendPermission } from '../../src/backend-config';

const demoUrl = 'https://59.110.105.35';
const sampleUrl = 'https://zhuanlan.zhihu.com/p/602235183';
const demoPermission = { origins: [backendPermission(demoUrl)] };
const configuredUrl = ref<unknown>();
const ready = ref(false);
const authorized = ref(false);
const busy = ref(false);
const status = ref('');
const demoSelected = computed(() => configuredUrl.value === demoUrl);
const exampleLink = computed(() => ready.value && demoSelected.value && authorized.value ? sampleUrl : '');
const needsConnection = computed(() => ready.value
  && (configuredUrl.value === undefined || (demoSelected.value && !authorized.value)));

async function readSettings() {
  try {
    const [stored, granted] = await Promise.all([
      browser.storage.local.get(BACKEND_URL_KEY),
      browser.permissions.contains(demoPermission),
    ]);
    configuredUrl.value = stored[BACKEND_URL_KEY];
    authorized.value = granted;
    ready.value = true;
  } catch {
    ready.value = false;
    status.value = '暂时无法读取服务设置。';
  }
}

const onStorageChanged: Parameters<typeof browser.storage.onChanged.addListener>[0] = (changes, area) => {
  if (area === 'local' && changes[BACKEND_URL_KEY]) void readSettings();
};
const onPermissionsRemoved = () => { void readSettings(); };

onMounted(() => {
  browser.storage.onChanged.addListener(onStorageChanged);
  browser.permissions.onRemoved.addListener(onPermissionsRemoved);
  void readSettings();
});
onUnmounted(() => {
  browser.storage.onChanged.removeListener(onStorageChanged);
  browser.permissions.onRemoved.removeListener(onPermissionsRemoved);
});

async function connectDemo() {
  if (busy.value || !needsConnection.value) return;
  busy.value = true;
  status.value = '';
  try {
    // Chromium requires the permission request to run in the click handler.
    if (!(await browser.permissions.request(demoPermission))) {
      status.value = '尚未授权。点击「连接演示服务」可以重试。';
      return;
    }
    const stored = await browser.storage.local.get(BACKEND_URL_KEY);
    if (stored[BACKEND_URL_KEY] !== undefined && stored[BACKEND_URL_KEY] !== demoUrl) {
      await readSettings();
      return;
    }
    await browser.storage.local.set({ [BACKEND_URL_KEY]: demoUrl });
    configuredUrl.value = demoUrl;
    authorized.value = true;
  } catch {
    status.value = '暂时无法保存演示服务，请重试。';
  } finally {
    busy.value = false;
  }
}

</script>

<template>
  <slot name="header" :sample-url="exampleLink" />
  <main>
    <section v-if="needsConnection" class="card demo-setup" aria-labelledby="demo-setup-heading">
      <h2 id="demo-setup-heading">开始试用</h2>
      <p>授权后即可使用预填的演示服务。整篇检查会将文章正文发送到该服务。</p>
      <button class="primary demo-connect" type="button" :disabled="busy" @click="connectDemo">
        {{ busy ? '正在授权…' : '连接演示服务' }}
      </button>
      <p v-if="status" class="demo-status" role="status">{{ status }}</p>
    </section>
    <slot v-else-if="ready" :sample-url="exampleLink" />
    <p v-else-if="status" class="notice" role="status">{{ status }}</p>
  </main>
</template>

<style scoped>
.demo-setup h2 { margin: 0 0 6px; }
.demo-setup p { color: #445672; }
.demo-connect { margin-top: 10px; }
.demo-status { margin-top: 8px; }
</style>

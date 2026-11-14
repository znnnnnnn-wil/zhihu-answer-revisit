<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { browser } from 'wxt/browser';
import { AUTO_CHECK_KEY, BACKEND_URL_KEY, DEFAULT_BACKEND_URL, backendPermission, normalizeBackendUrl } from '../../src/backend-config';

const address = ref(DEFAULT_BACKEND_URL);
const status = ref('');
const busy = ref(false);
const ready = ref(false);
const autoCheck = ref(true);

onMounted(async () => {
  try {
    const stored = await browser.storage.local.get([BACKEND_URL_KEY, AUTO_CHECK_KEY]);
    address.value = normalizeBackendUrl(stored[BACKEND_URL_KEY] ?? DEFAULT_BACKEND_URL);
    autoCheck.value = stored[AUTO_CHECK_KEY] !== false;
  } catch (error) {
    status.value = error instanceof Error ? error.message : '读取设置失败，请重新保存。';
  } finally { ready.value = true; }
});

async function saveAutoCheck(event: Event) {
  const input = event.target as HTMLInputElement;
  try {
    await browser.storage.local.set({ [AUTO_CHECK_KEY]: input.checked });
    autoCheck.value = input.checked;
  } catch {
    input.checked = autoCheck.value;
    status.value = '保存自动检查设置失败，请重试。';
  }
}

async function save() {
  if (busy.value || !ready.value) return;
  busy.value = true;
  status.value = '';
  try {
    const url = normalizeBackendUrl(address.value);
    // Request before any await so the browser retains the save button's user gesture.
    const granted = await browser.permissions.request({ origins: [backendPermission(url)] });
    if (!granted) { status.value = '未获得站点访问权限，原设置已保留。'; return; }
    await browser.storage.local.set({ [BACKEND_URL_KEY]: url });
    address.value = url;
    status.value = '已保存。已打开的知乎页面将重新加载勘误，可在侧栏检查连接。';
  } catch (error) {
    status.value = error instanceof Error ? error.message : '保存失败，请重试。';
  } finally { busy.value = false; }
}
</script>

<template>
  <main>
    <span class="brand">回</span>
    <h1>服务设置</h1>
    <p>连接同一服务的读者可以查看彼此共享的勘误。</p>
    <form @submit.prevent="save">
      <label for="address">勘误服务地址</label>
      <input id="address" v-model="address" type="url" required maxlength="2048" :disabled="busy || !ready" spellcheck="false" placeholder="https://api.example.com">
      <p class="hint">支持 HTTPS 云端地址及本机 HTTP 地址。保存时会申请该站点的访问权限；检查教程时，正文片段和报错会发送到此服务。</p>
      <div class="actions">
        <button type="submit" :disabled="busy || !ready">{{ busy ? '正在保存…' : '保存地址' }}</button>
        <button type="button" class="secondary" :disabled="busy || !ready" @click="address = DEFAULT_BACKEND_URL; status = '已填入本机地址，点击保存后生效。'">填入本机地址</button>
      </div>
      <p v-if="status" class="status" role="status">{{ status }}</p>
    </form>
    <label class="auto-check"><input type="checkbox" :checked="autoCheck" :disabled="!ready" @change="saveAutoCheck"> 自动检查知乎教程</label>
    <p class="hint">开启后，打开文章时会向勘误服务发送正文片段，用于判断是否为教程。关闭后仍可手动检查。</p>
  </main>
</template>

<style>
:root { font: 15px/1.65 "Microsoft YaHei", sans-serif; color: #17253b; background: #f4f7fb; }
* { box-sizing: border-box; }
body { margin: 0; }
main { max-width: 620px; margin: 8vh auto; padding: 32px; background: white; border: 1px solid #e0e7f1; border-radius: 16px; }
.brand { display: grid; place-items: center; width: 40px; height: 40px; border-radius: 11px; background: #2464e9; color: white; font-size: 24px; font-weight: bold; }
h1 { margin: 18px 0 8px; font-size: 24px; }
p { color: #53627a; }
form { margin-top: 28px; }
label { display: block; font-weight: 600; }
.auto-check { margin-top: 24px; }
.auto-check input { width: auto; }
input { width: 100%; margin-top: 8px; padding: 12px; border: 1px solid #bdcbe0; border-radius: 8px; font: inherit; }
.hint { font-size: 13px; }
.actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 22px; }
button { border: 1px solid #2464e9; border-radius: 8px; padding: 10px 16px; background: #2464e9; color: white; font: inherit; cursor: pointer; }
.secondary { background: white; color: #2455a8; border-color: #c9d7ec; }
button:disabled { opacity: .6; cursor: default; }
input:focus-visible, button:focus-visible { outline: 2px solid #2464e9; outline-offset: 3px; }
.status { padding: 12px; border-radius: 8px; background: #edf3ff; overflow-wrap: anywhere; }
@media (max-width: 660px) { main { margin: 20px 12px; padding: 24px; } }
</style>

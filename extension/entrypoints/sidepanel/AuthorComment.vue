<script setup lang="ts">
import { ref, watch } from 'vue';

const props = defineProps<{ draft: string }>();
const editableDraft = ref(props.draft);
const draftField = ref<HTMLTextAreaElement>();
const status = ref('');
const copying = ref(false);

watch(() => props.draft, draft => { editableDraft.value = draft; });
watch(editableDraft, () => { status.value = ''; });

async function copyComment() {
  const draft = editableDraft.value;
  copying.value = true;
  try {
    await navigator.clipboard.writeText(draft);
    if (editableDraft.value === draft) status.value = '已复制，可粘贴到评论区。';
  } catch {
    if (editableDraft.value === draft) {
      draftField.value?.focus();
      draftField.value?.select();
      status.value = '请手动复制选中的草稿。';
    }
  } finally {
    copying.value = false;
  }
}
</script>

<template>
  <details class="author-comment" @click.stop>
    <summary>给作者的修改建议</summary>
    <textarea ref="draftField" v-model="editableDraft" rows="5" aria-label="评论草稿" />
    <button type="button" :disabled="copying || !editableDraft.trim()" @click="copyComment">复制修改建议</button>
    <p class="field-label" role="status">{{ status }}</p>
  </details>
</template>

<style scoped>
.author-comment { border: 0; border-top: 1px solid #e0e7f1; border-radius: 0; margin: 10px 0 0; padding: 8px 0 0; cursor: default; }
.author-comment summary { color: #234f91; font-size: 12px; }
.author-comment textarea { margin: 8px 0; line-height: 1.5; }
.author-comment button { font-size: 12px; }
.author-comment p:not(:empty) { margin-top: 6px; }
</style>

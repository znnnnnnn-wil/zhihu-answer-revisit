import assert from 'node:assert/strict';
import test from 'node:test';
import { load } from './helpers/runtime.mjs';

const { formatAuthorComment } = load('src/sidepanel/author-comment.ts');
const versions = 'Python 3.8 及以上';
const summary = 'Python 3.8 移除了 time.clock()';
const readerChange = '用 time.perf_counter() 计算经过的时间。';
const authorChange = '请将计时示例中的 time.clock() 改为 time.perf_counter()，并注明适用的 Python 版本。';
const start = 'start = time.clock()';
const end = 'end = time.clock()';
const source = 'https://docs.python.org/3/whatsnew/3.8.html';
const member = (quote, authorSuggestion, evidenceUrl = source) => ({
  item: { quote, suggestion: readerChange, authorSuggestion, evidenceUrl },
});

test('单条提醒在评论草稿中使用作者改法', () => {
  const draft = formatAuthorComment({ summary, affectedVersions: versions, members: [member(start, authorChange)] });
  assert.ok(draft.startsWith('作者你好'));
  for (const field of [summary, versions, start, authorChange, source]) assert.ok(draft.includes(field));
  assert.ok(!draft.includes(readerChange));
});

test('旧提醒的评论草稿请作者更新教程，并保留具体做法作为参考', () => {
  for (const missingAuthorChange of [undefined, null, '   ']) {
    const draft = formatAuthorComment({
      summary, affectedVersions: versions, members: [member(start, missingAuthorChange)],
    });
    assert.ok(draft.includes('建议在教程中注明适用版本，并更新这段示例或操作说明。'));
    assert.ok(draft.includes('更新时可以参考下面的做法。\n' + readerChange));
  }
});

test('合并提醒保留总位置数，并去除重复的作者改法、引文和来源', () => {
  const extraSource = 'https://docs.python.org/3/library/time.html#time.perf_counter';
  const draft = formatAuthorComment({
    summary, affectedVersions: versions, suggestion: readerChange,
    members: [member(start, authorChange), member(end, authorChange), member(start, authorChange, extraSource),
      member(end, authorChange, 'javascript:alert(1)')],
  });
  assert.ok(draft.includes('共 4 处'));
  for (const item of [start, end, authorChange, source, extraSource]) {
    assert.equal(draft.split(item).length, 2);
  }
  assert.ok(!draft.includes(readerChange));
  assert.ok(!draft.includes('javascript:'));
});

test('混合提醒按原文位置使用作者改法或已复核的组级改法', () => {
  const groupChange = '读者用新版计时 API。';
  const draft = formatAuthorComment({
    summary, affectedVersions: versions, suggestion: groupChange,
    members: [member(start, authorChange), member(end), member(start, authorChange),
      member('elapsed = time.clock() - start', '请更新已用时的计算示例。')],
  });
  assert.ok(draft.includes(['原文第 1 处', start, '原文第 3 处', start, '建议改法', authorChange].join('\n')));
  assert.ok(draft.includes('原文第 2 处\n' + end + '\n建议改法\n建议在教程中注明适用版本'));
  assert.ok(draft.includes('更新时可以参考下面的做法。\n' + groupChange));
  assert.ok(draft.includes('原文第 4 处\nelapsed = time.clock() - start\n建议改法\n请更新已用时的计算示例。'));
  assert.equal(draft.split(authorChange).length, 2);
  assert.equal(draft.split(groupChange).length, 2);
  assert.ok(!draft.includes(readerChange));
});

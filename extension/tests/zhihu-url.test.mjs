import assert from 'node:assert/strict';
import test from 'node:test';
import { load } from './helpers/runtime.mjs';

const { parseZhihuSource, isZhihuContent } = load('src/zhihu-url.ts');
const { correctionKey } = load('src/corrections.ts');

test('文章和回答别名保留同一内容标识，参数与锚点不影响分组', () => {
  for (const source of [
    'https://zhuanlan.zhihu.com/p/123',
    'https://www.zhihu.com/en/article/123/?from=feed#part',
  ]) {
    const parsed = parseZhihuSource(source);
    assert.equal(parsed.kind, 'article');
    assert.equal(parsed.id, '123');
    assert.equal(correctionKey({ sourceUrl: source, quote: ' old\ntext ' }),
      correctionKey({ sourceUrl: 'https://zhuanlan.zhihu.com/p/123', quote: 'old text' }));
  }
  for (const source of [
    'https://www.zhihu.com/question/12/answer/456',
    'https://www.zhihu.com/en/answer/456',
    'https://zhihu.com/answer/456?from=feed',
  ]) {
    const parsed = parseZhihuSource(source);
    assert.equal(parsed.kind, 'answer');
    assert.equal(parsed.id, '456');
  }
});

test('页面支持策略保留原范围，内容标识兼容性不会扩大浏览器支持范围', () => {
  for (const source of [
    'https://zhuanlan.zhihu.com/p/123/',
    'https://www.zhihu.com/en/article/123',
    'https://www.zhihu.com/question/12/answer/456',
    'https://www.zhihu.com/en/answer/456',
  ]) assert.equal(isZhihuContent(source), true, source);
  for (const source of [
    'http://zhuanlan.zhihu.com/p/123',
    'https://zhihu.com/en/article/123',
    'https://www.zhihu.com/answer/456',
    'https://www.zhihu.com/question/12',
    'https://www.zhihu.com/p/123',
  ]) {
    assert.ok(parseZhihuSource(source), source);
    assert.equal(isZhihuContent(source), false, source);
  }
  for (const source of ['garbage', 'https://example.com/p/123', 'file:///p/123']) {
    assert.equal(parseZhihuSource(source), null);
    assert.equal(isZhihuContent(source), false);
  }
});

import assert from 'node:assert/strict';
import test from 'node:test';
import { A, config, flush, harness, contentHarness, url } from './helpers/runtime.mjs';

test('正文只标记有依据冲突的事实，并按本次检查位置跳转', async () => {
  const h = harness();
  h.store[config.AUTO_CHECK_KEY] = false;
  const fact = {
    id: 'result', statement: '主队三比零获胜', verdict: 'contradicted',
    explanation: '官方比分为三比一。',
    evidenceUrl: 'https://lolesports.com/en-US/leagues/worlds',
    occurrences: [{ segmentId: 'block-1', quote: 'old text' }],
  };
  let state = { id: 'check', phase: 'checking', findings: [], factChecks: [fact] };
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    return state;
  };
  const page = contentHarness(h);
  await flush();
  page.send({ type: 'start-check', url, serviceUrl: A, context: {} });
  await flush();
  assert.equal(h.calls.find(item => item.type === 'check-create').input.checkFacts, true);
  assert.equal(page.renders.at(-1).length, 0);
  state = { ...state, phase: 'completed', factChecks: [
    fact, { ...fact, id: 'correct', verdict: 'supported' },
    { ...fact, id: 'unknown', verdict: 'unverified', evidenceUrl: null },
  ] };
  await page.tick();
  assert.equal(page.renders.at(-1).length, 1);
  assert.equal(page.renders.at(-1)[0].quote, 'old text');
  const rendersBeforeMutation = page.renders.length;
  page.mutateBody();
  await page.tick();
  assert.ok(page.renders.length > rendersBeforeMutation);
  assert.equal(page.renders.at(-1).length, 1);
  const response = page.send({ type: 'locate-finding', checkId: 'check', url,
    serviceUrl: A, segmentId: 'block-1', quote: 'old text' });
  assert.equal(response.located, true);
  assert.equal(page.locatedTargets.at(-1), 2);
  assert.equal(page.send({ type: 'locate-finding', checkId: 'old-check', url,
    serviceUrl: A, segmentId: 'block-1', quote: 'old text' }).located, false);
  h.change('https://another-service.test');
  await flush();
  assert.equal(page.renders.at(-1).length, 0);
});

import { sendApiMessage } from './messaging';
import type { MessagingClient } from './messaging';
import { isActiveCheck } from './protocol';
import type { CheckInput, CheckState } from './protocol';

export function createCheckRunner(onChange: (state: CheckState | undefined) => void, client?: MessagingClient) {
  let current: CheckState | undefined;
  let service = '';
  let generation = 0;
  const cancelledStarts = new Set<number>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  function publish(state: CheckState | undefined) {
    current = state;
    onChange(state);
  }
  function cancelRunning() {
    if (!current || !isActiveCheck(current)) return;
    if (current.id) {
      void sendApiMessage({ type: 'check-stop', serviceUrl: service, id: current.id }, client).catch(() => {});
    } else {
      cancelledStarts.add(generation);
    }
  }
  function reset() {
    cancelRunning();
    generation++;
    clearTimeout(timer);
    publish(undefined);
  }
  function stop() {
    const state = current;
    if (!state || !isActiveCheck(state)) return;
    cancelRunning();
    generation++;
    clearTimeout(timer);
    publish({ ...state, phase: 'stopped', message: '已停止检查，保留已完成的结果。' });
  }
  async function poll(id: string, run: number) {
    if (run !== generation) return;
    try {
      const result = await sendApiMessage({ type: 'check-read', serviceUrl: service, id }, client);
      if (run !== generation) return;
      if (result.error !== undefined) throw new Error(result.error);
      publish({ ...result, omittedCharacters: current?.omittedCharacters });
      if (isActiveCheck(current)) timer = setTimeout(() => { void poll(id, run); }, 1500);
    } catch (error) {
      if (run === generation && current) publish({ ...current, phase: 'failed',
        message: error instanceof Error ? error.message : '检查连接中断，可手动重新检查。' });
    }
  }
  async function start(input: CheckInput, serviceUrl: string) {
    stop();
    const run = ++generation;
    service = serviceUrl;
    const classify = input.automatic && !input.checkFacts;
    publish({ id: '', phase: classify ? 'classifying' : 'checking', findings: [],
      checked: 0, total: input.segments.length,
      omittedCharacters: input.omittedCharacters,
      message: classify ? '正在判断这篇文章是否为教程…' : '正在开始核查…' });
    try {
      const result = await sendApiMessage({ type: 'check-create', serviceUrl, input }, client);
      if (run !== generation) {
        if (result.error === undefined && result.id && isActiveCheck(result) && cancelledStarts.has(run)) {
          void sendApiMessage({ type: 'check-stop', serviceUrl, id: result.id }, client).catch(() => {});
        }
        return;
      }
      if (result.error !== undefined) throw new Error(result.error);
      publish({ ...result, omittedCharacters: input.omittedCharacters });
      if (isActiveCheck(current)) timer = setTimeout(() => { void poll(result.id, run); }, 1500);
    } catch (error) {
      if (run === generation && current) publish({ ...current, phase: 'failed',
        message: error instanceof Error ? error.message : '检查未开始，可手动重试。' });
    } finally {
      cancelledStarts.delete(run);
    }
  }
  return { start, stop, reset, state: () => current, run: () => generation };
}

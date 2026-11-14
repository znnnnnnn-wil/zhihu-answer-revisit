import { browser } from 'wxt/browser';
import type { ApiRequest, ApiResponse, PageRequest, PageResponse, RuntimeRequest, RuntimeResponse } from './protocol';

export type MessagingClient = Pick<typeof browser, 'runtime' | 'tabs'>;

export function sendApiMessage<T extends ApiRequest>(message: T, client: MessagingClient = browser): Promise<ApiResponse<T>> {
  return client.runtime.sendMessage(message);
}

export function sendPageMessage<T extends PageRequest>(tabId: number, message: T, client: MessagingClient = browser): Promise<PageResponse<T>> {
  return client.tabs.sendMessage(tabId, message);
}

export function sendRuntimeMessage<T extends RuntimeRequest>(message: T, client: MessagingClient = browser): Promise<RuntimeResponse<T>> {
  return client.runtime.sendMessage(message);
}

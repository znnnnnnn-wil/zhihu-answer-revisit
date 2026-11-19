import type { AnalysisRequest, AnalysisResult, CheckInput, CheckState, ConfirmationTarget, DiagnosisInput, DiagnosisResult, PageContent, SharedCorrection } from './types';

export type * from './types';
export { isZhihuContent } from './zhihu-url';

export function isActiveCheck(state: Pick<CheckState, 'phase'> | undefined): boolean {
  return state?.phase === 'classifying' || state?.phase === 'checking';
}

export type ApiRequest =
  | { type: 'corrections'; url: string }
  | { type: 'diagnose'; serviceUrl: string; input: DiagnosisInput }
  | { type: 'analyze'; serviceUrl: string; input: AnalysisRequest }
  | { type: 'withdraw'; serviceUrl: string; id: string }
  | { type: 'check-create'; serviceUrl: string; input: CheckInput }
  | { type: 'check-read' | 'check-stop'; serviceUrl: string; id: string }
  | { type: 'confirmation-read'; serviceUrl: string; id: string }
  | { type: 'confirmation-set'; serviceUrl: string; id: string; targetId: string; confirmed: boolean }
  | { type: 'share'; serviceUrl: string; correction: Omit<SharedCorrection, 'id' | 'verificationStatus'> };

export interface ApiResponseMap {
  corrections: { corrections: SharedCorrection[] };
  diagnose: DiagnosisResult;
  analyze: AnalysisResult;
  withdraw: { withdrawn: boolean };
  'check-create': CheckState;
  'check-read': CheckState;
  'check-stop': CheckState;
  'confirmation-read': { targets: ConfirmationTarget[] };
  'confirmation-set': ConfirmationTarget;
  share: { correction: SharedCorrection };
}

export type ApiResult<T> = (T & { error?: never }) | ({ error: string } & Partial<T>);
export type ApiResponse<T extends ApiRequest> = ApiResult<ApiResponseMap[T['type']]>;

export type PageRequest =
  | { type: 'page-content' }
  | { type: 'diagnosis-selection'; url: string }
  | { type: 'check-state' }
  | { type: 'stop-check'; url: string; serviceUrl: string; run: number }
  | { type: 'start-check'; url: string; serviceUrl: string; context: Pick<AnalysisRequest, 'errorReport' | 'targetEnvironment' | 'evidence'> }
  | { type: 'filter-corrections'; corrections: SharedCorrection[] }
  | { type: 'locate-correction'; url: string; serviceUrl: string; correction: SharedCorrection }
  | { type: 'locate-finding'; url: string; serviceUrl: string; checkId: string; segmentId: string; quote: string; offset?: number | null }
  | { type: 'refresh-corrections' };

export interface PageResponseMap {
  'page-content': PageContent | null;
  'diagnosis-selection': { quote: string } | null;
  'check-state': { url: string; serviceUrl: string; state?: CheckState; run: number };
  'stop-check': { stopped: boolean };
  'start-check': { started: boolean; error?: string };
  'filter-corrections': SharedCorrection[];
  'locate-correction': { located: boolean };
  'locate-finding': { located: boolean };
  'refresh-corrections': { refreshed: boolean };
}

export type PageResponse<T extends PageRequest> = PageResponseMap[T['type']];

export type RuntimeNotification =
  | { type: 'open-correction'; correction: SharedCorrection; serviceUrl: string }
  | { type: 'open-fact-check'; id: string; checkId: string; serviceUrl: string }
  | { type: 'check-updated' };
export type RuntimeRequest = ApiRequest | RuntimeNotification;
export type RuntimeResponse<T extends RuntimeRequest> = T extends ApiRequest ? ApiResponse<T> : void;

const apiTypes = new Set<string>(['corrections', 'diagnose', 'analyze', 'withdraw', 'check-create', 'check-read', 'check-stop', 'share', 'confirmation-read', 'confirmation-set']);
const pageTypes = new Set<string>(['page-content', 'diagnosis-selection', 'check-state', 'stop-check', 'start-check', 'filter-corrections', 'locate-correction', 'locate-finding', 'refresh-corrections']);

function messageType(value: unknown): string | undefined {
  return typeof value === 'object' && value !== null && 'type' in value && typeof value.type === 'string'
    ? value.type : undefined;
}

// These guards route internal messages; request fields are checked by the API.
export function isApiRequest(value: unknown): value is ApiRequest {
  const type = messageType(value);
  return type !== undefined && apiTypes.has(type);
}

export function isPageRequest(value: unknown): value is PageRequest {
  const type = messageType(value);
  return type !== undefined && pageTypes.has(type);
}

export function isRuntimeRequest(value: unknown): value is RuntimeRequest {
  const type = messageType(value);
  return isApiRequest(value) || type === 'open-correction' || type === 'open-fact-check' || type === 'check-updated';
}

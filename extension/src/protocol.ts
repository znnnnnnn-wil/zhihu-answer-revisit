import type { Correction } from './content';

export interface Segment {
  id: string;
  text: string;
}

export interface PageContent {
  url: string;
  title: string;
  segments: Segment[];
  selection: string;
  totalCharacters?: number;
  omittedCharacters?: number;
}

export interface Finding {
  segmentId: string;
  quote: string;
  summary: string;
  affectedVersions: string;
  suggestion: string;
  evidenceUrl: string;
}

export interface AnalysisResult {
  findings: Finding[];
  message?: string;
}

export type SharedCorrection = Correction & {
  verificationStatus?: 'reader-confirmed' | 'reproduced';
  verifiedEnvironment?: string;
  canWithdraw?: boolean;
};

export interface SelectedCorrection {
  correction: SharedCorrection;
  serviceUrl: string;
  url?: string;
  timestamp: number;
}

export interface AnalysisRequest {
  sourceUrl: string;
  segments: Segment[];
  errorReport?: string;
  targetEnvironment?: string;
  evidence?: { url: string; excerpt: string }[];
}

export interface DiagnosisInput {
  sourceUrl: string;
  quote: string;
  errorReport: string;
  targetEnvironment?: string;
  referenceUrl?: string;
  referenceExcerpt?: string;
}

export interface DiagnosisResult {
  cause: string;
  fix: string;
  needsMoreInfo: boolean;
}

export interface CheckInput extends AnalysisRequest {
  title: string;
  automatic: boolean;
  omittedCharacters?: number;
}

export interface CheckState extends AnalysisResult {
  id: string;
  phase: 'classifying' | 'checking' | 'completed' | 'skipped' | 'failed' | 'stopped';
  message: string;
  checked: number;
  total: number;
  omittedCharacters?: number;
}

export type ApiRequest =
  | { type: 'corrections'; url: string }
  | { type: 'diagnose'; serviceUrl: string; input: DiagnosisInput }
  | { type: 'analyze'; serviceUrl: string; input: AnalysisRequest }
  | { type: 'withdraw'; serviceUrl: string; id: string }
  | { type: 'check-create'; serviceUrl: string; input: CheckInput }
  | { type: 'check-read' | 'check-stop'; serviceUrl: string; id: string }
  | { type: 'share'; serviceUrl: string; correction: Omit<SharedCorrection, 'id' | 'verificationStatus'> };

export type PageRequest =
  | { type: 'page-content' }
  | { type: 'diagnosis-selection'; url: string }
  | { type: 'check-state' }
  | { type: 'stop-check'; url: string; serviceUrl: string; run: number }
  | { type: 'start-check'; url: string; serviceUrl: string; context: Pick<AnalysisRequest, 'errorReport' | 'targetEnvironment' | 'evidence'> }
  | { type: 'filter-corrections'; corrections: SharedCorrection[] }
  | { type: 'locate-correction'; url: string; serviceUrl: string; correction: SharedCorrection }
  | { type: 'refresh-corrections' };

export function isZhihuContent(value: string): boolean {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return false;
  }
  if (url.protocol !== 'https:') return false;
  if (url.hostname === 'zhuanlan.zhihu.com') return /^\/p\/\d+\/?$/.test(url.pathname);
  return url.hostname === 'www.zhihu.com'
    && /^\/(?:question\/\d+\/answer\/\d+|en\/(?:article|answer)\/\d+)\/?$/.test(url.pathname);
}

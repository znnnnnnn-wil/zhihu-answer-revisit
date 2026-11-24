export interface Correction {
  id: string;
  sourceUrl: string;
  quote: string;
  summary: string;
  affectedVersions: string;
  suggestion: string;
  evidenceUrl: string;
}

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
  id?: string;
  segmentId: string;
  offset?: number | null;
  quote: string;
  summary: string;
  affectedVersions: string;
  suggestion: string;
  evidenceUrl: string;
  followAlong?: string | null;
  authorSuggestion?: string | null;
  evidenceQuote?: string | null;
}

export type FactOccurrence = Pick<Finding, 'segmentId' | 'quote'>;

export interface FactCheck {
  id: string;
  statement: string;
  verdict: 'supported' | 'contradicted' | 'unverified';
  explanation: string;
  occurrences: FactOccurrence[];
  evidenceUrl?: string | null;
  evidenceQuote?: string | null;
  evidenceQuotes?: string[] | null;
}

export interface AnalysisResult {
  findings: Finding[];
  groups?: IssueGroup[];
  message?: string;
}

export interface IssueGroup {
  id: string;
  summary: string;
  affectedVersions: string;
  suggestion?: string | null;
  findingIds: string[];
  citations: { evidenceId: string; quote: string }[];
}

export interface ConfirmationTarget {
  id: string;
  count: number;
  confirmed: boolean;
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
  outcome?: 'issue' | 'no_issue' | 'needs_info';
  cause: string;
  fix: string;
  needsMoreInfo: boolean;
}

export interface CheckInput extends Omit<AnalysisRequest, 'segments'> {
  title: string;
  automatic: boolean;
  text: string;
  omittedCharacters?: number;
}

export interface CheckState extends AnalysisResult {
  id: string;
  unverifiedVersionFindings?: Finding[];
  reviewMessage?: string | null;
  insufficientEvidence?: boolean;
  unlocatedCandidates?: number;
  unverifiedConfirmations?: number;
  incomplete?: boolean;
  retryableWindows?: number;
  factChecks?: FactCheck[] | null;
  factCoverageLimited?: boolean;
  phase: 'classifying' | 'checking' | 'completed' | 'skipped' | 'failed' | 'stopped';
  message: string;
  checked: number;
  total: number;
  omittedCharacters?: number;
}

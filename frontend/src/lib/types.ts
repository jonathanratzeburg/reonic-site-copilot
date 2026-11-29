export type LangCode = "en" | "es" | "de" | "fr" | "pt";

export type ItemType = "radio" | "checkbox" | "freetext" | "image" | "signature";

export type ItemStatus =
  | "filled"
  | "missing"
  | "conflict"
  | "needs human"
  | "not possible";

export interface SchemaItem {
  id: string;
  type: ItemType;
  label: string;
  options?: string[];
  option_labels?: Record<string, string>;
  hint?: string;
  required?: boolean;
  code?: string;
  part?: string;
}

export interface SchemaSegment {
  id: string;
  title: string;
  items: SchemaItem[];
}

export interface SchemaBlock {
  id: string;
  title: string;
  segments: SchemaSegment[];
}

export interface ChecklistSchema {
  id: string;
  title: string;
  blocks: SchemaBlock[];
}

export interface EvidenceEntry {
  type: "photo" | "transcript" | "signature" | "human";
  file?: string;
  detail?: string;
  segment?: number;
  quote?: string;
  translation?: string;
  note?: string;
  item_id?: string;
  signer?: string;
}

export interface ConflictChoice {
  source: "photo" | "conversation";
  value: string | string[];
  file?: string;
  segment?: number;
}

export interface ItemResult {
  value: string | string[] | null;
  status: ItemStatus;
  confidence?: number;
  note?: string;
  evidence?: EvidenceEntry[];
  conflict_choices?: ConflictChoice[];
  signed?: boolean;
}

export interface FlagEntry {
  level: "high" | "medium" | "low";
  text: string;
  source?: string;
  item_id?: string;
}

export interface PhotoBox {
  box: [number, number, number, number];
  label: string;
  level: "high" | "medium" | "low" | "info";
}

export interface PhotoSpec {
  label: string;
  value: string;
}

export interface PhotoMeta {
  name: string;
  source: "upload" | "live";
  caption: string;
  quality: { usable: boolean; issues?: string[] } | null;
  boxes: PhotoBox[];
  specs: PhotoSpec[];
  slot_id: string | null;
  assigned_slots: string[];
}

export interface TranscriptSegment {
  idx: number;
  speaker?: string;
  text: string;
  source?: "live" | "batch";
  lang?: string;
}

export interface VisitEvent {
  text: string;
  level?: string;
  ts?: number;
}

export interface ReadinessBlocker {
  item_id: string;
  label: string;
  type?: ItemType;
  status: ItemStatus;
}

export interface ReadinessInfo {
  status: "ready" | "needs_review" | "blocked";
  score: number;
  key_done: number;
  key_total: number;
  optional_open: number;
  blockers: ReadinessBlocker[];
}

export interface OpenSegmentInfo {
  segment: string;
  open: number;
  first_open_id: string;
}

export interface VisitProgress {
  stage: "idle" | "photos" | "transcript" | "done";
  done: number;
  total: number;
}

export interface VisitState {
  id: string;
  title: string;
  created: number;
  updated: number;
  version: number;
  unchanged?: boolean;
  progress: VisitProgress;
  result: {
    items: Record<string, ItemResult>;
    flags: FlagEntry[];
  };
  counts: {
    filled: number;
    missing: number;
    conflict: number;
    "needs human": number;
    "not possible": number;
  };
  readiness?: ReadinessInfo;
  segments_open?: OpenSegmentInfo[];
  photos: PhotoMeta[];
  segments: TranscriptSegment[];
  events: VisitEvent[];
  blocks_off: string[];
  codes?: Record<string, { code: string; part?: string }>;
}

export interface VisitSummary {
  id: string;
  title: string;
  created: number;
  updated: number;
  language: string;
  version: number;
  done: number;
  total: number;
  photo_count: number;
  signed: boolean;
  counts?: {
    conflict?: number;
    filled?: number;
    missing?: number;
  };
}

export interface HealthInfo {
  gemini: boolean;
  gradium: boolean;
  tavily: boolean;
  llm_model?: string;
  vision_model?: string;
  schema?: string;
}

export interface LanguageMeta {
  code: LangCode;
  label: string;
  native: string;
  voice_id: string;
  voice_name: string;
}

export interface OrderedItem {
  it: SchemaItem;
  seg: SchemaSegment;
  block: SchemaBlock;
  r: ItemResult;
  isKey: boolean;
}

export type ActiveModal =
  | null
  | "report"
  | "photos"
  | "transcript"
  | "scope"
  | "new"
  | "visits"
  | "signature";

export type OrbMode =
  | "idle"
  | "connecting"
  | "listening"
  | "speaking"
  | "user"
  | "muted";

export type ReticleState = "" | "scanning" | "captured" | "warn";

export interface CoachState {
  text: string;
  tone: "neutral" | "good" | "bad";
  visible: boolean;
}

export interface ConfirmState {
  text: string;
  np: boolean;
  visible: boolean;
}

export type ChecklistFilter = "all" | "open" | "conflict" | "photos" | "filled";

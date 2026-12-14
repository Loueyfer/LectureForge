export type UUID = string;

export interface User {
  id: UUID;
  email: string;
  full_name: string;
  institution: string;
  locale: "en" | "de";
  created_at: string;
}

export interface Course {
  id: UUID;
  title: string;
  code: string;
  term: string;
  description: string;
  language: string;
  created_at: string;
  updated_at: string;
  lecture_count: number;
  generation_count: number;
}

export type LectureStatus = "pending" | "processing" | "ready" | "failed";

export interface Lecture {
  id: UUID;
  course_id: UUID;
  title: string;
  filename: string;
  file_size: number;
  page_count: number;
  language: string | null;
  language_confidence: number | null;
  status: LectureStatus;
  error: string | null;
  position: number;
  meta: Record<string, unknown>;
  job_id: UUID | null;
  created_at: string;
}

export interface Topic {
  id: UUID;
  lecture_id: UUID;
  name: string;
  summary: string;
  page_start: number;
  page_end: number;
}

export interface JobStep {
  key: string;
  label: string;
  status: "pending" | "running" | "done" | "skipped" | "failed";
  detail: string;
}

export interface Job {
  id: UUID;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number;
  stage: string;
  message: string;
  steps: JobStep[];
  result: Record<string, unknown>;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export type ContentType =
  | "exam"
  | "quiz"
  | "homework"
  | "practice_set"
  | "exam_versions"
  | "solutions"
  | "rubric"
  | "study_guide"
  | "lecture_summary"
  | "flashcards"
  | "glossary";

export type ItemType =
  | "multiple_choice"
  | "multiple_select"
  | "true_false"
  | "short_answer"
  | "long_answer"
  | "numerical"
  | "problem"
  | "proof"
  | "coding"
  | "fill_in_blank";

export interface Option {
  label: string;
  text: string;
  correct: boolean;
}

export interface Citation {
  source_id?: string;
  chunk_id: UUID;
  lecture_id: UUID;
  lecture_title: string;
  page_start: number;
  page_end: number;
  section?: string;
  excerpt: string;
}

export interface RubricCriterion {
  criterion: string;
  points: number;
  description: string;
}

export interface Item {
  id: UUID;
  generation_id: UUID;
  position: number;
  version: string;
  group_key: string;
  kind: "question" | "flashcard" | "section" | "term";
  item_type: string;
  topic: string;
  question: string;
  options: Option[];
  answer: string;
  solution: string;
  points: number;
  difficulty: "easy" | "medium" | "hard";
  bloom_level: string;
  citations: Citation[];
  validation: {
    grounded?: boolean | null;
    correct?: boolean | null;
    clear?: boolean | null;
    issues?: string[];
    suggestion?: string;
    solver_agrees?: boolean | null;
    attempts?: number;
    from_bank?: boolean;
    manual?: boolean;
    solver?: { answer?: string; agrees?: boolean | null; explanation?: string };
  };
  rubric: RubricCriterion[];
  duplicate: { kind?: "bank" | "internal"; similarity?: number; question?: string; bank_question_id?: UUID };
  status: "ok" | "flagged";
  extra: { key_terms?: string[]; practice?: { question: string; answer: string }[]; calibration?: string };
  history_count: number;
  updated_at: string;
}

export interface GenerationOptions {
  num_items: number;
  item_types: ItemType[];
  difficulty: { easy: number; medium: number; hard: number };
  total_points: number | null;
  num_versions: number;
  include_bank_question_ids: UUID[];
  duration_minutes: number | null;
  source_generation_id: UUID | null;
}

export interface Generation {
  id: UUID;
  course_id: UUID;
  content_type: ContentType;
  title: string;
  language: string;
  prompt: string;
  lecture_ids: UUID[];
  options: GenerationOptions;
  status: "queued" | "running" | "ready" | "failed";
  job_id: UUID | null;
  blueprint: { instructions?: string; slots?: unknown[] };
  report: {
    warnings?: string[];
    counts?: { items: number; flagged: number; duplicates: number; sources: number };
    calibration?: {
      target: Record<string, number>;
      actual: Record<string, number>;
      bloom: Record<string, number>;
      rounds: number;
    };
    validation_rounds?: { attempt: number; checked: number; passed: number; sent_back: number }[];
    models?: Record<string, string>;
  };
  error: string | null;
  created_at: string;
  updated_at: string;
  item_count: number;
}

export interface GenerationDetail extends Generation {
  items: Item[];
  job: Job | null;
}

export interface BankQuestion {
  id: UUID;
  course_id: UUID | null;
  item_type: string;
  topic: string;
  question: string;
  options: Option[];
  answer: string;
  solution: string;
  points: number;
  difficulty: string;
  bloom_level: string;
  language: string;
  tags: string[];
  citations: Citation[];
  rubric: RubricCriterion[];
  times_used: number;
  created_at: string;
}

export interface CoverageTopic {
  id: UUID;
  name: string;
  summary: string;
  page_start: number;
  page_end: number;
  status: "covered" | "partial" | "missed";
  score: number;
  items: { id: UUID; position: number; version: string; similarity: number; question: string }[];
}

export interface Coverage {
  lectures: { id: UUID; title: string; language: string | null; topics: CoverageTopic[] }[];
  summary: { covered: number; partial: number; missed: number; total: number; coverage: number };
}

export interface Stats {
  courses: number;
  lectures: number;
  generations: number;
  active_jobs: number;
  usage: { agent: string; provider: string; model: string; calls: number; prompt_tokens: number; completion_tokens: number; failures: number }[];
}

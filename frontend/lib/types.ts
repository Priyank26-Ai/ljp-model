export type Role = "admin" | "student";

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  must_change_password: boolean;
  batch_id: number | null;
  batch_name: string | null;
  created_at: string;
}

export interface Batch {
  id: number;
  name: string;
  student_count: number;
}

export interface StudentList {
  items: User[];
  total: number;
  page: number;
  page_size: number;
}

export interface ImportResult {
  created: { row: number; email: string; full_name: string; temp_password: string | null }[];
  skipped: { row: number; email: string; reason: string }[];
}

export type QType = "mcq" | "true_false" | "short" | "long";
export type Difficulty = "easy" | "medium" | "hard";

export interface Material {
  id: number;
  title: string;
  source_type: "file" | "text";
  original_filename: string | null;
  kind: string | null;
  size_bytes: number;
  status: "pending" | "processing" | "ready" | "failed";
  error: string | null;
  char_count: number;
  chunk_count: number;
  created_at: string;
}

export interface Question {
  id: number;
  position: number;
  type: QType;
  text: string;
  options: string[] | null;
  correct_option: number | null;
  model_answer: string | null;
  explanation: string | null;
  difficulty: Difficulty;
  marks: number;
  topic: string | null;
  source_excerpt: string | null;
  grounded: boolean;
}

export interface Exam {
  id: number;
  kind: "written" | "viva";
  title: string;
  description: string | null;
  status: "draft" | "published";
  duration_minutes: number;
  negative_marking: number;
  proctoring_mode: "off" | "basic" | "strict";
  max_violations: number;
  generation_status: "none" | "queued" | "running" | "done" | "failed";
  generation_error: string | null;
  generation_warning: string | null;
  total_marks: number;
  created_at: string;
  published_at: string | null;
  questions: Question[];
}

export interface ExamListItem {
  id: number;
  kind: "written" | "viva";
  title: string;
  status: "draft" | "published";
  generation_status: Exam["generation_status"];
  question_count: number;
  total_marks: number;
  duration_minutes: number;
  created_at: string;
}

export interface StudentExamItem {
  id: number;
  kind: "written" | "viva";
  title: string;
  description: string | null;
  duration_minutes: number;
  question_count: number;
  total_marks: number;
  proctoring_mode: "off" | "basic" | "strict";
  max_violations: number;
  state: "upcoming" | "available" | "in_progress" | "submitted" | "missed";
  available_from: string | null;
  available_until: string | null;
  seconds_remaining: number | null;
}

export interface StudentQuestion {
  id: number;
  number: number;
  type: QType;
  text: string;
  marks: number;
  options: { id: number; text: string }[] | null;
}

export interface SavedAnswer {
  question_id: number;
  selected_option: number | null;
  text_answer: string | null;
}

export interface AttemptView {
  exam_id: number;
  title: string;
  description: string | null;
  duration_minutes: number;
  negative_marking: number;
  proctoring_mode: "off" | "basic" | "strict";
  max_violations: number;
  violation_count: number;
  snapshot_interval_seconds: number;
  status: "in_progress" | "submitted";
  started_at: string;
  deadline_at: string;
  server_time: string;
  seconds_remaining: number;
  total_questions: number;
  questions: StudentQuestion[];
  answers: SavedAnswer[];
}

export interface AssignmentRow {
  user_id: number;
  full_name: string;
  email: string;
  batch_name: string | null;
  available_from: string | null;
  available_until: string | null;
  attempt_status: "not_started" | "in_progress" | "submitted";
  started_at: string | null;
  submitted_at: string | null;
  submit_reason: string | null;
  violation_count: number;
  snapshot_count: number;
}

export interface AttemptResultRow {
  attempt_id: number | null;
  user_id: number;
  full_name: string;
  email: string;
  batch_name: string | null;
  attempt_status: "not_started" | "in_progress" | "submitted";
  grading_status: "pending" | "partial" | "graded";
  score: number | null;
  max_score: number | null;
  percentage: number | null;
  started_at: string | null;
  submitted_at: string | null;
  submit_reason: string | null;
  violation_count: number;
}

export interface ExamResultsOut {
  exam_id: number;
  title: string;
  total_marks: number;
  negative_marking: number;
  assigned_count: number;
  submitted_count: number;
  graded_count: number;
  average_score: number | null;
  highest_score: number | null;
  lowest_score: number | null;
  attempts: AttemptResultRow[];
}

export interface GradedQuestionOut {
  question_id: number;
  position: number;
  type: Question["type"];
  text: string;
  marks: number;
  options: string[] | null;
  correct_option: number | null;
  model_answer: string | null;
  explanation: string | null;
  selected_option: number | null;
  text_answer: string | null;
  score: number | null;
  is_correct: boolean | null;
  feedback: string | null;
}

export interface AttemptResultDetail {
  attempt_id: number;
  exam_id: number;
  exam_title: string;
  exam_kind: "written" | "viva";
  user_id: number;
  full_name: string;
  email: string;
  batch_name: string | null;
  status: "in_progress" | "submitted";
  grading_status: "pending" | "partial" | "graded";
  score: number | null;
  max_score: number | null;
  percentage: number | null;
  started_at: string;
  submitted_at: string | null;
  submit_reason: string | null;
  violation_count: number;
  questions: GradedQuestionOut[];
}

export interface ProctoringReport {
  student_name: string;
  student_email: string;
  proctoring_mode: "off" | "basic" | "strict";
  max_violations: number;
  violation_count: number;
  attempt_status: string;
  submit_reason: string | null;
  consent_at: string | null;
  events: { id: number; type: string; detail: string | null; counted: boolean; occurred_at: string }[];
  snapshots: { id: number; taken_at: string; faces: number | null; size_bytes: number }[];
}

export interface VivaMessage {
  role: "ai" | "student";
  kind: "question" | "followup" | "answer";
  text: string;
}

export interface VivaState {
  exam_id: number;
  title: string;
  description: string | null;
  status: "in_progress" | "submitted";
  submit_reason: string | null;
  duration_minutes: number;
  seconds_remaining: number;
  server_time: string;
  question_number: number;
  total_questions: number;
  question_kind: "conceptual" | "practical" | null;
  awaiting_answer: boolean;
  allow_voice: boolean;
  voice_engine: "server" | "browser";
  max_answer_chars: number;
  messages: VivaMessage[];
  proctoring_mode: "off" | "basic" | "strict";
  max_violations: number;
  violation_count: number;
  snapshot_interval_seconds: number;
}

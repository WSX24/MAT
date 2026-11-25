export interface SessionPosition { slide: number; unit_index: number; from_progress?: boolean }
export interface Recap {
  completed?: boolean
  elapsed_sec: number
  slides_covered?: number
  units_given?: number
  qa_count: number
  topics: string[]
  summary?: string
}
export interface CourseRequirements {
  course_title: string; subject: string; stage: string; goal: string
  student_level: string; prerequisite: string; weeks: number; hours_per_week: number
  key_topics: string[]; summary: string
}
export interface BuilderAskTool {
  name: 'ask_user_question'; call_id: string; intro?: string
  questions: Array<{ id: string; header?: string; question: string; multiple?: boolean; options: Array<{label:string;description?:string}> }>
  answered: boolean; answer: string
}
export interface BuilderConfirmTool {
  name: 'confirm_course_requirements'; call_id: string; reply?: string
  requirements: CourseRequirements; decision: '' | 'accepted' | 'rejected'; feedback?: string
}
export interface BuilderMessage {
  id: string | number; role: 'user' | 'assistant' | 'system'; text: string; at?: string
  tool?: BuilderAskTool | BuilderConfirmTool; kind?: string; course_id?: string
}
export interface OutlineUnit { id?: string; number?: number; title: string; summary?: string; knowledge_points?: string[]; hours?: number }
export interface OutlineChapter { id?: string; number?: number; title: string; summary?: string; units: OutlineUnit[] }
export interface CourseOutline { course_title?: string; subject?: string; stage?: string; goal?: string; summary?: string; student_level?:string; weeks?:number; hours_per_week?:number; chapters: OutlineChapter[]; chapter_count?:number;unit_count?:number }
export interface Job {
  id: string; status: string; stage: string; stage_label?: string; percent: number; error?: string
  log_tail?: string[]; log?: string[]; degraded?: boolean
  ppt_status?: string; script_status?: string
  updates?: Array<{seq:number;at:string;stage:string;percent:number;message:string}>
}
export interface BuilderSession {
  id: string; title?: string; phase: string; revision: number; messages: BuilderMessage[]
  requirements: CourseRequirements | null; outline: CourseOutline | null
  task: (Partial<Job> & {kind?:string}) | null; course_id?: string; unit_designs_count?: number; degraded?: boolean
}
export interface UnitView {
  id: string; course_id: string; chapter: string; title: string; order_index: number
  preparation: { ppt_status: string; script_status: string }
  learning: { status: 'not_started' | 'in_progress' | 'completed'; session_id?:string }
  action: 'generate_ppt' | 'view_preparation' | 'retry_ppt' | 'retry_script' | 'start' | 'continue' | 'replay'
  job?: Job | null; ppt_url?: string; script_url?: string; degraded?:boolean
  slides?: number; est_sec?:number; design?: unknown
}
export interface CourseSummary {
  id: string; title: string; subject: string; goal?:string; stage?:string
  unit_count?:number; unit_ready_count?:number; created_at?:string;updated_at?:string
  progress?: {started?:number;completed?:number;percent?:number}
  outline?: CourseOutline | null
}
export interface CourseDetail extends CourseSummary {
  outline: CourseOutline | null; chapters: Array<{id?:string;title:string;units:UnitView[]}>; units: UnitView[]
}
export interface SessionCreated { session_id:string;resumed:boolean;position:SessionPosition;ws_url?:string }
export interface ReplayEvent {seq:number;offset_ms:number;kind:string;payload:Record<string,unknown>}
export interface ReplayPage {session_id:string;duration_sec:number;events:ReplayEvent[];next_cursor:number|null}
export interface LearningRecord {
  id: string
  session_id: string
  unit_id: string
  course_id: string
  title: string
  subject: string
  created_at: string
  summary: string
  details: {elapsed_sec:number;qa_count:number;reexplain_count:number;questions?:string[];report_url?:string}
}
export interface LearningStats {completed_units:number;elapsed_sec:number;qa_count:number;reexplain_count:number}

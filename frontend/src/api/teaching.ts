import { apiRequest } from './client'
import { currentUser } from './accounts'
import type { BuilderSession, CourseDetail, CourseSummary, Job, LearningRecord, LearningStats, Recap, ReplayPage, SessionCreated, UnitView } from './teachingTypes'

const id = encodeURIComponent
function write<T>(path:string, body:unknown = {}):Promise<T> {
  return apiRequest<T>(path,'POST',body,{'X-Expected-User':currentUser.value?.id ?? ''})
}
export const teaching = {
  createBuilder: (message:string) => write<BuilderSession>('/course-builder/sessions',{message}),
  listBuilders: () => apiRequest<{items:BuilderSession[]}>('/course-builder/sessions'),
  getBuilder: (builderId:string) => apiRequest<BuilderSession>(`/course-builder/sessions/${id(builderId)}`),
  message: (session:BuilderSession,text:string) => write<BuilderSession>(`/course-builder/sessions/${id(session.id)}/messages`,{text,expected_revision:session.revision}),
  confirmRequirements: (session:BuilderSession,accepted:boolean,feedback='') => write<BuilderSession>(`/course-builder/sessions/${id(session.id)}/confirm-requirements`,{accepted,feedback,expected_revision:session.revision}),
  confirmOutline: (session:BuilderSession) => write<BuilderSession>(`/course-builder/sessions/${id(session.id)}/outline/confirm`,{expected_revision:session.revision}),
  courses: () => apiRequest<{items:CourseSummary[]}>('/courses'),
  course: (courseId:string) => apiRequest<CourseDetail>(`/courses/${id(courseId)}`),
  unit: (unitId:string,signal?:AbortSignal) => apiRequest<UnitView>(`/units/${id(unitId)}`,'GET',undefined,{},signal),
  unitPpt: (unitId:string,signal?:AbortSignal) => apiRequest<{unit_id:string;has_ppt:boolean;job:Job|null;preparation:UnitView['preparation']}>(`/units/${id(unitId)}/ppt`,'GET',undefined,{},signal),
  generatePpt: (unitId:string,confirm=false) => write<Job>(`/units/${id(unitId)}/ppt`,{confirm_out_of_order:confirm}),
  retryScript: (unitId:string) => write<Job>(`/units/${id(unitId)}/script/retry`),
  start: (unitId:string) => write<SessionCreated>('/sessions',{unit_id:unitId}),
  end: (sessionId:string) => write<{ok?:boolean;recap?:Recap}>(`/sessions/${id(sessionId)}/end`),
  report: (sessionId:string) => apiRequest<Recap>(`/sessions/${id(sessionId)}/report`),
  replay: (sessionId:string,after=0) => apiRequest<ReplayPage>(`/sessions/${id(sessionId)}/replay?after_seq=${after}&limit=1000`),
  learningRecords: () => apiRequest<{items:LearningRecord[]}>('/me/learning-records'),
  learningStats: () => apiRequest<LearningStats>('/me/learning-stats'),
}
export function errorText(error:unknown):string {return error instanceof Error ? error.message : '操作失败，请重试。'}
export function formatDate(value?:string):string {return value ? new Date(value).toLocaleString('zh-CN') : '—'}
export function formatClock(seconds:number):string {const n=Math.max(0,Math.floor(seconds || 0));return `${Math.floor(n/60)}:${String(n%60).padStart(2,'0')}`}
export const actionLabels:Record<UnitView['action'],string> = {
  generate_ppt:'生成本节课件',view_preparation:'查看准备进度',retry_ppt:'重试课件生成',retry_script:'重试授课脚本',start:'开始上课',continue:'继续上课',replay:'回放',
}

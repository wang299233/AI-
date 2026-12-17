export const labels: Record<string,string> = {prd:'PRD','api-docs':'API 文档',prompts:'开发提示词'}
export const docs = Object.keys(labels)
export const categories = ['功能需求','业务规则','权限控制','数据约束','异常处理','非功能需求','页面交互']
export const states: Record<string,string> = {
  covered:'✓ 完整覆盖',partial:'◐ 部分覆盖',missing:'− 遗漏',conflict:'! 冲突',
  unknown:'? 证据不足',unchecked:'○ 未检查',not_applicable:'— 不适用',
}
export interface Requirement {
  requirement_id:string
  revision:number
  description:string
  category:string
  priority:string
  title:string
  confirmation_status:string
  acceptance_criteria:string[]
  applicable_documents:string[]
  source:string
  source_evidence:string
  source_path:string
  action:string
  parents:Record<string,number>
}
export interface Proof {
  document_type:string
  document_version_id:string
  evidence_quote:string
  evidence_location:string
  start:number
  end:number
}
export interface Cell extends Proof {
  coverage_status:string
  reason:string
  suggestion:string
}
export interface Finding {
  issue_id:string
  issue_type:string
  severity:string
  requirement_ids:string[]
  affected_documents:string[]
  evidence:Proof[]
  description:string
  expected_behavior:string
  suggested_fix:string
  resolution_status:string
  ignore_reason?:string
}
export interface Report {
  job_id?:string
  state:string
  skipped:boolean
  history:{id:string,status:string,phase:string,created_at:string,error?:string}[]
  requirements:Requirement[]
  rows:Record<string,{status:string,cells:Record<string,Cell>}>
  documents:Record<string,{id:string,content:string}|null>
  issues:Finding[]
  stats:Record<string,number|null>
  run_summary?:{total_input_tokens:number,total_output_tokens:number,llm_call_count:number,total_duration_ms:number}
  cache_hits:number
  rejected_evidence:number
  checked_at?:string
}
export type Proposal = { id:string, diff:string, location:string }
export async function request<T>(path:string, body?:unknown):Promise<T> {
  const response = await fetch('/api/'+path, body===undefined ? {} : {
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail==='string'?data.detail:data.detail?.message || '请检查输入内容或稍后重试')
  return data
}

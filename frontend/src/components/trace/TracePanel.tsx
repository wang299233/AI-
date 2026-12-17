import {useEffect,useRef,useState} from 'react'
import {readJobStream} from '../../utils/jobStream'
import {request,labels,type Report,type Proposal,type Proof,type Requirement,type Finding} from '../../services/trace'
import Ledger from './Ledger'
import {Issues,Matrix} from './Review'
import './trace.css'

const titles:Record<string,string> = {confirmed:'已确认',covered:'完整覆盖',partial:'部分覆盖',missing:'遗漏',conflict:'冲突',
  pending:'待确认',coverage:'需求覆盖率',high:'高风险问题',completion_rate:'检查完成率',remaining:'未完成',unchecked:'尚未检查'}
const stateText:Record<string,string> = {completed:'检查完成',partial:'阶段性结果',unchecked:'尚未检查',stale:'结果已过期'}
const tabs=['需求清单','追踪矩阵','一致性问题']
const percentage=(n:number|null)=>n===null?'—':(n*100).toFixed(1)+'%'

export default function TracePanel({sid,close}:{sid:string,close:()=>void}) {
  const path='trace/'+sid
  const [tab,setTab]=useState(0)
  const [data,setData]=useState<Report>()
  const [history,setHistory]=useState('')
  const [revisions,setRevisions]=useState<Requirement[]>([])
  const [busy,setBusy]=useState(false)
  const [phase,setPhase]=useState('')
  const [error,setError]=useState('')
  const [focus,setFocus]=useState('')
  const [proposal,setProposal]=useState<Proposal>()
  const [proof,setProof]=useState<Proof>()
  const ref=useRef<HTMLDialogElement>(null)
  const reload=async (id='')=>{
    const report=await request<Report>(path+(id?'?job_id='+id:''))
    setData(report)
    setHistory(id)
    setFocus('')
    setProposal(undefined)
  }
  async function act(fn:()=>Promise<void>){
    setBusy(true)
    setError('')
    try{await fn();return true}
    catch(e){setError(e instanceof Error?e.message:'操作失败，请重试');return false}
    finally{setBusy(false)}
  }
  useEffect(()=>{
    const dialog=ref.current!
    dialog.showModal()
    void act(()=>reload())
    return ()=>dialog.close()
  },[sid])
  const latest=data?.history[0]
  const running=latest && ['pending','running'].includes(latest.status)?latest.id:''
  useEffect(()=>{
    if(!running)return
    const ac=new AbortController()
    setPhase('准备检查')
    // 事件流只更新检查进度，结束后重新读取服务端核验过的矩阵。
    void readJobStream(running,{onPhase:setPhase,onSnapshot:s=>setPhase(s.phase)},ac.signal)
      .catch(e=>{if(!ac.signal.aborted)setError(e.message)})
      .finally(()=>{if(!ac.signal.aborted){setPhase('');void act(()=>reload())}})
    return ()=>ac.abort()
  },[running])
  function check(full=false,retry=false){
    void act(async()=>{
      await request(retry?'jobs/'+latest?.id+'/retry':'jobs',{session_id:sid,artifact:'trace',payload:{full}})
      await reload()
      setTab(1)
    })
  }
  function preview(i:Finding,d:string){
    const instruction=window.prompt('补充修订指令。没有关联需求时请明确最终规则。生成预览将调用模型。','')
    if(instruction!==null)void act(async()=>setProposal(await request<Proposal>(path+'/preview',{
      job_id:data?.job_id,issue_id:i.issue_id,doc:d,instruction,
    })))
  }
  const readOnly=!!history||!!running
  const usage=data?.run_summary
  const original=proof&&data?.documents[proof.document_type]
  // 后端引文偏移按 Unicode 码点计算，直接按 UTF-16 下标切片可能错位。
  const chars=Array.from(original?.content||'')
  return <dialog ref={ref} className="trace-dialog" onCancel={e=>{e.preventDefault();close()}}>
    <div className="sticky top-0 z-10 border-b bg-white p-4">
      <div className="trace-tools">
        <h2 className="mr-auto text-lg font-semibold">需求追踪与一致性检查</h2>
        <button disabled={busy} onClick={()=>void act(()=>reload())}>刷新</button>
        <button disabled={!!running||busy||!!history} onClick={()=>check(true)}>完整重新检查</button>
        <button className="primary" disabled={!!running||busy||!!history} onClick={()=>check()}>开始增量检查</button>
        <button onClick={close}>返回方案</button>
      </div>
      {error&&<p role="alert" className="mt-2 text-red-700">{error}</p>}
      {running&&<p role="status" className="text-indigo-700">检查中 · {phase||latest?.phase}，可关闭页面</p>}
      {busy&&<p role="status">处理中，请稍候…</p>}
    </div>
    {data&&<fieldset disabled={busy} className="min-w-0 p-5">
      <div className="trace-tools">
        <strong className={data.state==='completed'?'text-emerald-700':'text-amber-700'}>{stateText[data.state]} {history?'· 历史快照（只读）':''}</strong>
        <select value={history} onChange={e=>void act(()=>reload(e.target.value))} aria-label="历史检查">
          <option value="">当前方案</option>
          {data.history.filter(h=>h.status==='completed').map(h=><option key={h.id} value={h.id}>{new Date(h.created_at).toLocaleString()} {h.phase==='stale'?'执行期间已过期':''}</option>)}
        </select>
        {latest?.status==='failed'&&<><span className="text-red-700">最近检查失败 · {latest.error}</span><button onClick={()=>check(false,true)}>重试</button></>}
        {data.skipped&&<span>已跳过 API 文档</span>}
        {data.rejected_evidence>0&&<span>已剔除 {data.rejected_evidence} 条无效证据</span>}
      </div>
      <div className="my-4 grid grid-cols-2 gap-2 sm:grid-cols-5 xl:grid-cols-6">
        {Object.entries(titles).map(([k,title])=><div className="rounded-lg border bg-white p-3" key={k}>
          <small>{title}</small><div className="text-xl font-semibold">{['coverage','completion_rate'].includes(k)?percentage(data.stats[k]):data.stats[k]}</div>
        </div>)}
      </div>
      {data.checked_at&&<small>上次检查 {new Date(data.checked_at).toLocaleString()}　</small>}
      <p className="text-xs text-slate-500">在线自检 · 分母仅含已完成检查的适用需求（{data.stats.completed} 条），忽略问题仍计入风险。模型仅在主动检查或生成修订时调用。</p>
      {usage&&<small>调用 {usage.llm_call_count} 次 · 输入 {usage.total_input_tokens} / 输出 {usage.total_output_tokens} Tokens · 缓存命中 {data.cache_hits} · {usage.total_duration_ms} ms</small>}
      <div className="trace-tools my-4 border-b pb-3">
        {tabs.map((name,i)=><button key={name} className={tab===i?'primary':''} onClick={()=>{setTab(i);setFocus('')}}>{name}</button>)}
      </div>
      {tab===0&&<Ledger key={history} items={data.requirements} readOnly={readOnly} revisions={revisions}
        loadHistory={()=>void act(async()=>setRevisions(await request<Requirement[]>(path+'/history')))}
        change={body=>act(async()=>{const updates=await request<Requirement[]>(path+'/requirements',body);await reload()
          if(!updates.length)setError('未找到新的原文，请检查来源或已有清单。')})}/>}
      {tab===1&&<Matrix data={data} locate={setProof} problems={id=>{setFocus(id);setTab(2)}} recheck={readOnly?undefined:()=>check()}/>}
      {tab===2&&<Issues data={data} locate={setProof} focus={focus} clear={()=>setFocus('')} readOnly={readOnly} preview={preview}
        ignore={i=>{const reason=window.prompt('请填写忽略原因，忽略不会提高覆盖率')
          if(reason?.trim())void act(async()=>{await request(path+'/ignore',{job_id:data.job_id,issue_id:i.issue_id,reason});await reload()})}}/>}
      {proposal&&<div className="trace-overlay"><div className="trace-card">
        <strong>确认片段差异 · {proposal.location}</strong>
        <p>应用将新增版本。修改 PRD 后需重新确认基线。</p>
        <pre>{proposal.diff.split('\n').map((line,i)=><div key={i} className={line.startsWith('+')?'bg-green-100':line.startsWith('-')?'bg-red-100':''}>{line}</div>)}</pre>
        {error&&<p className="text-red-700">{error}</p>}
        <button onClick={()=>setProposal(undefined)}>取消</button>
        <button className="primary" onClick={()=>void act(async()=>{await request(path+'/apply/'+proposal.id,{});window.location.reload()})}>确认应用并刷新</button>
      </div></div>}
      {proof&&original&&<div className="trace-overlay"><div className="trace-card">
        <div className="trace-tools"><strong>{labels[proof.document_type]} · {proof.evidence_location}</strong>
          <button onClick={()=>setProof(undefined)}>关闭原文</button></div>
        <pre>{chars.slice(0,proof.start).join('')}<mark ref={el=>el?.scrollIntoView({block:'center'})}>{proof.evidence_quote}</mark>{chars.slice(proof.end).join('')}</pre>
      </div></div>}
    </fieldset>}
  </dialog>
}

import {useState,useEffect,useRef} from 'react'
import {labels, docs, states, categories,type Finding, type Report,type Proof} from '../../services/trace'

type Common = {data:Report, locate:(e:Proof)=>void}
export function Matrix({data,locate,problems,recheck}:Common & {problems:(id:string)=>void,recheck?:()=>void}){
  const [status,setStatus]=useState('')
  const [type,setType]=useState('')
  const [query,setQuery]=useState('')
  const [exceptions,setExceptions]=useState(false)
  const [active,setActive]=useState('')
  const list=data.requirements.filter(r=>{
    const row=data.rows[r.requirement_id]
    return row && (!type||type===r.category) && (!status||status===row.status||Object.values(row.cells).some(c=>c.coverage_status===status))
      && (!exceptions||!['covered','not_applicable'].includes(row.status))
      && [r.requirement_id,r.title,r.description].join(' ').toLowerCase().includes(query.toLowerCase())
  })
  const badge=(s:string)=><span className={'trace-status '+s}>{states[s]}</span>
  const row=data.rows[active]
  const details=useRef<HTMLDivElement>(null)
  useEffect(()=>{if(active)details.current?.scrollIntoView({block:'nearest'})},[active])
  return <>
    <div className="trace-tools">
      <input placeholder="搜索编号或关键词" value={query} onChange={e=>setQuery(e.target.value)}/>
      <select value={status} onChange={e=>setStatus(e.target.value)}><option value="">所有状态</option>{Object.entries(states).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
      <select value={type} onChange={e=>setType(e.target.value)}><option value="">所有类型</option>{categories.map(t=><option key={t}>{t}</option>)}</select>
      <label><input type="checkbox" checked={exceptions} onChange={e=>setExceptions(e.target.checked)}/> 只看异常</label>
      {recheck&&<button onClick={recheck}>增量复查</button>}
    </div>
    <div className="overflow-x-auto">
      <table><thead><tr>{['需求 ID','需求描述',...docs.map(d=>labels[d]),'综合状态','操作'].map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{list.map(r=>{
          const id=r.requirement_id, item=data.rows[id]
          return <tr key={id} className={active===id?'bg-indigo-50':''}><td>{id}</td><td>{r.description}</td>
            {docs.map(d=><td key={d}><button title={item.cells[d].reason} onClick={()=>setActive(id)}>{badge(item.cells[d].coverage_status)}</button></td>)}
            <td>{badge(item.status)}</td><td><button onClick={()=>setActive(active===id?'':id)}>证据</button>
              {data.issues.some(i=>i.requirement_ids.includes(id))&&<button onClick={()=>problems(id)}>问题与修订</button>}</td></tr>
        })}</tbody></table>
    </div>
    {!list.length&&<p className="py-8 text-center">暂无匹配的已确认需求</p>}
    {row&&<div ref={details} className="trace-card"><strong>{active} · 原文依据</strong>
      {docs.map(d=>{
        const c=row.cells[d]
        return <div className="mt-3" key={d}>{labels[d]}　{badge(c.coverage_status)} {c.reason} {c.suggestion}
          {c.evidence_quote&&<blockquote>{c.evidence_quote} <button onClick={()=>locate(c)}>定位 {c.evidence_location}</button></blockquote>}</div>
      })}</div>}
  </>
}

const severity:Record<string,string>={high:'高',medium:'中',low:'低'}
const kinds:Record<string,string>={decision:'需要决策',conflict:'规则冲突',partial:'部分覆盖',missing:'遗漏',unconfirmed:'未确认限制',incomplete:'待补充'}
type Props=Common & {focus:string,clear:()=>void,readOnly:boolean,ignore:(i:Finding)=>void,preview:(i:Finding,d:string)=>void}
export function Issues({data,locate,focus,clear,readOnly,ignore,preview}:Props){
  const [reverse,setReverse]=useState(false)
  const list=data.issues.filter(i=>!focus||i.requirement_ids.includes(focus))
  if(reverse)list.reverse()
  return <>
    <div className="trace-tools">
      <button onClick={()=>setReverse(!reverse)}>风险{reverse?'从低到高 ↑':'从高到低 ↓'}</button>
      {focus&&<button onClick={clear}>{focus} × 查看全部</button>}
      {!list.length&&<p>暂无问题记录，请结合检查完成率判断。</p>}
    </div>
    {list.map(i=><article key={i.issue_id} className="trace-card">
      <div className="trace-tools"><strong className={i.severity==='high'?'text-red-700':'text-amber-700'}>{severity[i.severity]}风险 · {kinds[i.issue_type]}</strong>
        <strong>{i.description}</strong>
        <small>{i.resolution_status==='ignored'?'已忽略，未解决 · '+i.ignore_reason:'待处理'}</small></div>
      {data.requirements.filter(r=>i.requirement_ids.includes(r.requirement_id)).map(r=><p key={r.requirement_id}>已确认 · {r.requirement_id}　{r.description}</p>)}
      <div className="grid gap-3 md:grid-cols-2">{i.evidence.map(e=><blockquote key={e.document_type}>
        <small>{labels[e.document_type]||e.document_type} · {e.document_version_id}</small>
        <p className="whitespace-pre-wrap">{e.evidence_quote}</p>
        {labels[e.document_type]&&<button onClick={()=>locate(e)}>定位原文 {e.evidence_location}</button>}
      </blockquote>)}</div>
      <p>预期　{i.expected_behavior}</p><p>建议　{i.suggested_fix}</p>
      {!readOnly&&<div className="trace-tools mt-3">
        {i.issue_type!=='decision'&&i.affected_documents.map(d=><button key={d} onClick={()=>preview(i,d)}>定向修订 {labels[d]}</button>)}
        {i.resolution_status!=='ignored'&&<button onClick={()=>ignore(i)}>忽略并记录原因</button>}
      </div>}
    </article>)}
  </>
}

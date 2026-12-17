import {useState} from 'react'
import {categories,docs,labels,type Requirement} from '../../services/trace'

type Props = {
  items:Requirement[]
  change:(body:unknown)=>Promise<boolean>
  revisions:Requirement[]
  loadHistory:()=>void
  readOnly:boolean
}
const status:Record<string,string> = {confirmed:'已确认',pending:'待确认',disabled:'已停用'}
const sources:Record<string,string> = {summary:'结构化摘要',clarification:'用户澄清',baseline:'PRD 基线',imported:'导入的 PRD',manual:'手动新增',split:'拆分',merge:'合并'}

export default function Ledger({items,change,revisions,loadHistory,readOnly}:Props) {
  const [selected,setSelected] = useState<string[]>([])
  const [editing,setEditing] = useState<Requirement|null>()
  const [scope,setScope] = useState<string[]>([])
  const [automatic,setAutomatic] = useState(true)
  const [history,setHistory] = useState('')
  const [transformText,setTransformText]=useState('')
  const [mode,setMode]=useState<'split'|'merge'>()
  const [source,setSource] = useState('summary')
  const chosen = items.filter(r=>selected.includes(r.requirement_id))
  const targets = (list:Requirement[])=>Object.fromEntries(list.map(r=>[r.requirement_id,r.revision]))
  async function save(body:unknown) {
    if(await change(body)){
      setSelected([])
      setMode(undefined)
      setEditing(undefined)
      setHistory('')
    }
  }
  function edit(r:Requirement|null) {
    setEditing(r)
    setAutomatic(!r)
    setScope(r?.applicable_documents||[])
  }
  function transform(merge:boolean){
    setMode(merge?'merge':'split')
    setTransformText(chosen.map(r=>r.description).join('；'))
  }
  function submitTransform(){
    const input=transformText
    const merge=mode==='merge'
    if(!input?.trim())return
    const descriptions=merge?[input]:input.split('\n').filter(x=>x.trim())
    if(descriptions.length===1 && !merge){window.alert('拆分至少需要两行');return}
    void save({action:merge?'merge':'split',targets:targets(chosen),items:descriptions.map(description=>({description}))})
  }
  return <>
    {!readOnly && <div className="trace-tools">
      <button className="primary" onClick={()=>edit(null)}>＋ 新增需求</button>
      <select value={source} onChange={e=>setSource(e.target.value)} aria-label="需求来源">
        {Object.keys(sources).slice(0,4).map(k=><option key={k} value={k}>{sources[k]}</option>)}
      </select>
      <button onClick={()=>void save({action:'import',source})}>提取待确认项</button>
      <button disabled={!chosen.length} onClick={()=>void save({action:'confirm',targets:targets(chosen)})}>确认所选 ({chosen.length})</button>
      <button disabled={chosen.length!==1} onClick={()=>transform(false)}>拆分</button>
      <button disabled={chosen.length<2} onClick={()=>transform(true)}>合并</button>
      <button disabled={!chosen.length} onClick={()=>window.confirm('停用所选需求并保留历史？') && void save({action:'disable',targets:targets(chosen)})}>停用</button>
    </div>}
    {mode&&!readOnly&&<div className="trace-overlay"><div className="trace-card">
      <strong>{mode==='merge'?'填写合并后的规则':'每行填写一条新需求'} · 确定后原需求停用</strong>
      <textarea rows={6} value={transformText} onChange={e=>setTransformText(e.target.value)}/>
      <button onClick={()=>setMode(undefined)}>取消</button>
      <button className="primary" onClick={submitTransform}>确定并生成待确认项</button>
    </div></div>}
    {editing!==undefined && !readOnly && <form key={editing?.requirement_id||'new'} className="trace-card space-y-3" onSubmit={event=>{
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      const item = {...Object.fromEntries(['title','description','category','priority'].map(k=>[k,fields.get(k)])),
        acceptance_criteria:String(fields.get('criteria')).split('\n').filter(x=>x.trim()),
        applicable_documents:automatic?null:scope}
      void save({action:editing?'edit':'add',targets:targets(editing?[editing]:[]),items:[item]})
    }}>
      <div className="trace-tools">
        <input name="title" placeholder="标题（可选）" defaultValue={editing?.title}/>
        <select name="category" defaultValue={editing?.category}><option value="">自动分类</option>{categories.map(k=><option key={k}>{k}</option>)}</select>
        <select name="priority" defaultValue={editing?.priority||'P1'}>{['P0','P1','P2','P3'].map(k=><option key={k}>{k}</option>)}</select>
      </div>
      <textarea name="description" required placeholder="描述业务规则或用户行为" defaultValue={editing?.description}/>
      <textarea name="criteria" placeholder="验收条件，每行一条" defaultValue={editing?.acceptance_criteria.join('\n')}/>
      <div className="trace-tools">
        <label><input type="checkbox" checked={automatic} onChange={e=>setAutomatic(e.target.checked)}/> 自动判断适用文档</label>
        {docs.map(d=><label key={d}><input type="checkbox" disabled={automatic} checked={!automatic&&scope.includes(d)}
          onChange={e=>setScope(e.target.checked?[...scope,d]:scope.filter(k=>k!==d))}/> {labels[d]}</label>)}
        <button className="primary" disabled={!automatic&&!scope.length}>保存为待确认</button>
        <button type="button" onClick={()=>setEditing(undefined)}>取消</button>
      </div>
    </form>}
    {!items.length && <p className="py-12 text-center">暂无需求。可提取原文或手动新增，确认后参与检查。</p>}
    {items.map(r=>{
      const id=r.requirement_id
      return <div key={id} className="trace-card">
        <div className="trace-tools">
          {!readOnly&&r.confirmation_status!=='disabled'&&<input type="checkbox" aria-label={'选择 '+id} checked={selected.includes(id)} onChange={e=>setSelected(e.target.checked?[...selected,id]:selected.filter(k=>k!==id))}/>}
          <strong>{id} · {r.title}</strong>
          <span className="text-slate-500">{r.category} · {r.priority} · v{r.revision} · {status[r.confirmation_status]}</span>
          <span className="flex-1"/>
          {!readOnly&&r.confirmation_status!=='disabled'&&<>
            {r.confirmation_status==='pending'&&<button onClick={()=>void save({action:'confirm',targets:targets([r])})}>确认</button>}
            <button onClick={()=>edit(r)}>编辑与范围</button></>}
          {!readOnly&&<button onClick={()=>{setHistory(history===id?'':id);loadHistory()}}>历史</button>}
        </div>
        <p className="my-2 whitespace-pre-wrap">{r.description}</p>
        <small>{r.applicable_documents.map(k=>labels[k]).join(' · ')}　{r.acceptance_criteria.join(' / ')}</small>
        <details><summary>来源 · {sources[r.source]} {r.source_path} {Object.keys(r.parents).join('、')}</summary>{r.source_evidence}</details>
        {history===id&&revisions.filter(v=>v.requirement_id===id).map(v=><p key={v.revision}>v{v.revision} · {status[v.confirmation_status]} · {v.description} · {v.applicable_documents.join('/')} · {v.acceptance_criteria.join(' / ')}</p>)}
      </div>
    })}
  </>
}

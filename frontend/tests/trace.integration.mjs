// 由后端的 tests/trace_http.py 启动，使用真实 HTTP 请求和 SSE 解析器。
import assert from 'node:assert/strict'
import {createServer} from 'vite'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const base=process.env.TRACE_TEST_URL
if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base||'')) throw Error('Run backend/tests/trace_http.py')
const server=await createServer({server:{middlewareMode:true,watch:null,hmr:false},optimizeDeps:{noDiscovery:true}})
try{
  const {request}=await server.ssrLoadModule('/src/services/trace.ts')
  const {readJobStream}=await server.ssrLoadModule('/src/utils/jobStream.ts')
  const {Matrix,Issues}=await server.ssrLoadModule('/src/components/trace/Review.tsx')
  const {default:Ledger}=await server.ssrLoadModule('/src/components/trace/Ledger.tsx')
  const original=global.fetch
  global.fetch=(path,opts)=>original(new URL(path,base),opts)
  const sid=(await request('session/save',{session_data:{viewState:'review-prd',entryMode:'prd',
    prdContent:'# 导出\n普通用户可导出\n# 说明\n不变',manualPrdInput:'仅管理员可导出'}})).id
  const path='trace/'+sid
  const items=await request(path+'/requirements',{action:'import',source:'imported'})
  assert.match(renderToStaticMarkup(React.createElement(Ledger,{items,revisions:[]})),/待确认/)
  await request(path+'/requirements',{action:'confirm',targets:{'REQ-001':1}})
  async function check(){
    const {job_id}=await request('jobs',{artifact:'trace',session_id:sid,payload:{}})
    const status=await request(path)
    assert.equal(status.history[0].id,job_id)
    const events=[]
    await readJobStream(job_id,{onSnapshot:x=>events.push(x),onPhase:x=>events.push(x)})
    assert.ok(events.length)
    return request(path)
  }
  const data=await check()
  assert.equal(data.rows['REQ-001'].status,'conflict')
  assert.match(renderToStaticMarkup(React.createElement(Matrix,{data})),/冲突/)
  const issues=renderToStaticMarkup(React.createElement(Issues,{data}))
  assert.match(issues,/普通用户可导出/)
  assert.match(issues,/定向修订 PRD/)
  const diff=await request(path+'/preview',{job_id:data.job_id,issue_id:data.issues[0].issue_id,doc:'prd'})
  assert.match(diff.diff,/\+仅管理员可导出/)
  await request(path+'/apply/'+diff.id,{})
  const changed=await request(path)
  assert.equal(changed.state,'stale')
  assert.equal(changed.documents.prd.content,'# 导出\n仅管理员可导出\n# 说明\n不变')
  const current=await check()
  assert.equal(current.stats.covered,0)
  assert.equal(current.stats.remaining,1)
  assert.equal(current.stats.coverage,null)
  assert.equal(current.rows['REQ-001'].cells.prd.coverage_status,'covered')
  assert.equal((await check()).run_summary.llm_call_count,0)
  console.log('TRACE_HTTP_OK')
}finally{await server.close()}

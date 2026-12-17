import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'vite';

const server = await createServer({
  configFile: false, appType: 'custom', optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, watch: null, hmr: false },
});
const { readJobStream, ConnectionLost } = await server.ssrLoadModule('/src/utils/jobStream.ts');
await server.close();
const original = global.fetch;
test.afterEach(() => { global.fetch = original; });

const stream = (...events) => new Response(events.map(e => 'data: ' + JSON.stringify(e) + '\n\n').join('') + 'data: [DONE]\n\n');
const snap = { type: 'snapshot', status: 'running', artifact: 'prd', phase: 'rewriting', draft_content: '一' };

test('重连以完整快照替换已显示正文，保留修订阶段', async () => {
  const replies = [
    stream(snap, { type: 'text_delta', content: '二' }),
    Response.json(snap),
    stream({ ...snap, draft_content: '一二' }, { type: 'text_delta', content: '三' }, { type: 'done', final_prd: '一二三' }),
  ];
  let text = '';
  global.fetch = async () => replies.shift();
  const result = await readJobStream('id', {
    onSnapshot(s) { assert.equal(s.phase, 'rewriting'); text = s.draft_content; },
    onChunk(c) { text += c; },
  });
  assert.equal(result.final_prd, '一二三');
  assert.equal(text, result.final_prd);
  assert.equal(replies.length, 0);
});

test('丢失完成事件时 GET 恢复结果', async () => {
  const urls = [];
  global.fetch = async url => {
    urls.push(url);
    return urls.length === 1 ? stream(snap) : Response.json({
      ...snap, status: 'completed', result: { final_prd: '完整' },
    });
  };
  assert.equal((await readJobStream('id', {})).final_prd, '完整');
  assert.deepEqual(urls, ['/api/jobs/id/stream', '/api/jobs/id']);
});

test('服务端失败与取消均不重连', async () => {
  let calls = 0;
  global.fetch = async () => { calls++; return stream({ type: 'error', message: '模型失败' }); };
  await assert.rejects(readJobStream('id', {}), /模型失败/);
  await assert.rejects(readJobStream('id', {}, AbortSignal.abort()), { name: 'AbortError' });
  assert.equal(calls, 1);
});

test('网络持续中断最多重连三次', async () => {
  let count = 0;
  global.fetch = async () => { count++; throw new TypeError('offline'); };
  await assert.rejects(readJobStream('id', {}), ConnectionLost);
  assert.equal(count, 8);
});

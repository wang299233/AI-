import type { RunSummary } from '../types';
import type { JobStreamHandlers } from '../types/job';
import { StreamError } from '../services/api';

import { getJob } from '../services/jobApi';
import type { JobSnapshot } from '../types/job';

export class ConnectionLost extends Error {}

function restore(job: JobSnapshot, handlers: JobStreamHandlers) {
  handlers.onSnapshot?.({ ...job, type: 'snapshot' });
  if (job.status === 'failed' || job.status === 'cancelled') {
    throw new StreamError(job.error || '后台任务已中断');
  }
  if (job.status === 'completed') {
    const result = job.result ?? (job.artifact === 'prd'
      ? { final_prd: job.draft_content, review: job.review }
      : { content: job.draft_content });
    if ('run_summary' in result && result.run_summary) handlers.onRunSummary?.(result.run_summary as RunSummary);
    return result;
  }
}

export async function readJobStream(
  jobId: string,
  handlers: JobStreamHandlers,
  signal: AbortSignal = new AbortController().signal,
): Promise<unknown> {
  for (let attempt = 0; attempt <= 3; attempt++) {
    signal.throwIfAborted();
    const ac = new AbortController();
    const cancel = () => ac.abort();
    signal.addEventListener('abort', cancel);
    let idle = setTimeout(cancel, 35000);
    try {
      const response = await fetch(`/api/jobs/${jobId}/stream`, { signal: ac.signal });
      if (!response.ok || !response.body) throw new ConnectionLost();
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let hasSummary = false;
      try {
        stream: while (true) {
          const { done, value } = await reader.read();
          signal.throwIfAborted();
          if (done) break;
          clearTimeout(idle);
          idle = setTimeout(cancel, 35000);
          // 网络分块可能截断中文字符或一整行事件，保留解码状态和未结束的行。
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() ?? '';
          for (const line of lines) {
            if (!line.startsWith('data:')) continue;
            const data = line.slice(5).trim();
            if (data === '[DONE]') break stream;
            const event = JSON.parse(data);
            switch (event.type) {
              case 'error':
                throw new StreamError(event.message || '生成失败', event.code, event.request_id);
              case 'snapshot': handlers.onSnapshot?.(event); break;
              case 'chunk':
              case 'text_delta': handlers.onChunk?.(event.content); break;
              case 'phase': handlers.onPhase?.(event.phase); break;
              case 'review': handlers.onReview?.(event.content); break;
              case 'run_summary': {
                const { type: _type, ...summary } = event;
                handlers.onRunSummary?.(summary as RunSummary);
                hasSummary = true;
                break;
              }
              case 'done':
                if (!hasSummary && event.run_summary) handlers.onRunSummary?.(event.run_summary);
                return event;
            }
          }
        }
      } finally {
        void reader.cancel().catch(() => {});
      }
    } catch (err) {
      signal.throwIfAborted();
      if (err instanceof StreamError) throw err;
    } finally {
      clearTimeout(idle);
      signal.removeEventListener('abort', cancel);
      ac.abort();
    }

    // 连接中断后先查任务状态，已完成的任务直接恢复结果，无需再次订阅。
    const check = new AbortController();
    const abortCheck = () => check.abort();
    const timer = setTimeout(abortCheck, 10000);
    signal.addEventListener('abort', abortCheck);
    const job = await getJob(jobId, check.signal).catch(() => null);
    clearTimeout(timer);
    signal.removeEventListener('abort', abortCheck);
    signal.throwIfAborted();
    const result = job && restore(job, handlers);
    if (result) return result;
    // 只重连原任务，不重新提交生成请求。
    if (attempt < 3) {
      await new Promise<void>((resolve) => {
        const finish = () => {
          clearTimeout(delay);
          signal.removeEventListener('abort', finish);
          resolve();
        };
        const delay = setTimeout(finish, 500 * 2 ** attempt);
        signal.addEventListener('abort', finish);
      });
    }
  }
  throw new ConnectionLost('连接中断，后台任务可能仍在运行。请刷新恢复进度。');
}

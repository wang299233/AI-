import { useEffect, useRef, useState } from 'react';
import type { DocType, Message, PrdGenerationStage, PrdReviewResult } from '../types';
import type { GeneratePrdStreamResult } from '../types';
import type { JobSnapshot } from '../types/job';
import type { RequirementsSummary, V2ViewState } from '../services/sessionService';
import { createJob, getJob, retryJob } from '../services/jobApi';
import { ConnectionLost, readJobStream } from '../utils/jobStream';
import {
  contentArtifactFromJob,
  finalizeStepsForArtifact,
  generatingViewFor,
  isOptimizeArtifact,
  jobPhaseToSsePhase,
  optimizeArtifactFor,
  reviewViewFor,
  setContentForArtifact,
} from '../utils/jobViews';
import type { useGenerationObservability } from './useGenerationObservability';
import { getErrorMessage } from '../utils/streamErrors';

type SessionLoadState = 'idle' | 'loading' | 'ready' | 'not_found' | 'error';

type ContentSetters = {
  setPrdContent: (v: string) => void;
  setApiDocsContent: (v: string) => void;
  setPromptsContent: (v: string) => void;
};

export type UseGenerationJobOptions = {
  sessionId: string | undefined;
  sessionLoadState: SessionLoadState;
  failedJobId?: string | null;
  activeJobId: string | null | undefined;
  messages: Message[];
  obs: ReturnType<typeof useGenerationObservability>;
  setContent: ContentSetters;
  setViewState: (v: V2ViewState) => void;
  setPrdReviewResult: (v: PrdReviewResult | null) => void;
  setStreamingContent: (v: string) => void;
  setError: (v: string) => void;
  setActiveJobId: (v: string | null | undefined) => void;
  onInvalidateBaseline?: () => void;
};

function messagesForPayload(messages: Message[]) {
  return messages.map((m) => ({
    role: m.role === 'ai' ? 'assistant' : m.role,
    content: m.content,
  }));
}

export function useGenerationJob(options: UseGenerationJobOptions) {
  const {
    sessionId,
    sessionLoadState,
    activeJobId,
    messages,
    obs,
    setContent,
    setViewState,
    setPrdReviewResult,
    setStreamingContent,
    setError,
    setActiveJobId,
    onInvalidateBaseline,
  } = options;

  const [isJobRunning, setIsJobRunning] = useState(false);
  const [isOptimizingJob, setIsOptimizingJob] = useState(false);
  const [failedJob, setFailedJob] = useState<JobSnapshot | null>(null);
  const starting = useRef(false);
  const owner = useRef(sessionId);

  useEffect(() => {
    owner.current = sessionId;
    starting.current = false;
    setFailedJob(null);
    setIsJobRunning(false);
    setIsOptimizingJob(false);
    setStreamingContent('');
    setError('');
    return () => { owner.current = undefined; };
  }, [sessionId]);

  useEffect(() => {
    const id = options.failedJobId;
    if (!id || activeJobId || sessionLoadState !== 'ready') return;
    const ac = new AbortController();
    void getJob(id, ac.signal).then(job => {
      if (!ac.signal.aborted && job.session_id === sessionId && job.status === 'failed') {
        setFailedJob(job);
        setError(job.error || '任务已中断');
      }
    }).catch(() => {});
    return () => ac.abort();
  }, [sessionId, activeJobId, options.failedJobId, sessionLoadState]);

  useEffect(() => {
    if (!activeJobId || !sessionId || sessionLoadState !== 'ready') return;
    const ac = new AbortController();
    const { signal } = ac;
    setIsJobRunning(true);
    setFailedJob(null);
    setError('');
    async function subscribe(id: string) {
      let job: JobSnapshot | undefined;
      let accumulated = '';
      let stage: PrdGenerationStage = 'writing';
      try {
        for (let i = 0; i < 3 && !job; i++) {
          signal.throwIfAborted();
          job = await getJob(id, AbortSignal.any([signal, AbortSignal.timeout(10000)])).catch(() => undefined);
        }
        signal.throwIfAborted();
        if (!job || job.session_id !== sessionId) throw new ConnectionLost('无法获取任务状态，请刷新重试');
        const { artifact } = job;
        const target = contentArtifactFromJob(artifact);
        const optimize = isOptimizeArtifact(artifact);
        setIsOptimizingJob(optimize);
        setViewState(optimize ? reviewViewFor(artifact) : generatingViewFor(artifact));
        if (!optimize) {
          if (artifact === 'prd') obs.beginPrdGeneration();
          else if (artifact === 'api-docs') obs.beginApiDocsGeneration();
          else obs.beginPromptsGeneration();
        }
        const handlers = optimize ? undefined : artifact === 'prd'
          ? obs.createPrdHandlers() : artifact === 'api-docs'
            ? obs.createApiDocsHandlers() : obs.createPromptsHandlers();
        const phaseChanged = (phase: string) => {
          handlers?.onPhase?.(phase);
          if (artifact !== 'prd') return;
          if (phase === 'writer_started') stage = 'writing';
          if (phase === 'review_started') stage = 'reviewing';
          if (phase === 'rewrite_started') {
            stage = 'rewriting';
            accumulated = '';
            setStreamingContent('');
          }
        };
        const result = await readJobStream(id, {
          onSnapshot(snap) {
            const phase = jobPhaseToSsePhase(snap.phase);
            if (phase) phaseChanged(phase);
            // 重连快照包含此前收到的增量，必须替换已有草稿，不能继续追加。
            accumulated = snap.draft_content;
            setStreamingContent(accumulated);
          },
          onPhase: phaseChanged,
          onChunk(chunk) {
            accumulated += chunk;
            setStreamingContent(accumulated);
          },
          onRunSummary(summary) {
            obs.handleRunSummary(summary, {
              artifact: target,
              finalizeSteps: optimize ? undefined : (s) => finalizeStepsForArtifact(target, s),
            });
          },
        }, signal) as Partial<GeneratePrdStreamResult> & { content?: string };
        signal.throwIfAborted();
        setContentForArtifact(target, result.final_prd ?? result.content ?? accumulated, setContent);
        if (target === 'prd') {
          setPrdReviewResult(result.review ?? null);
          onInvalidateBaseline?.();
        }
        setViewState(reviewViewFor(artifact));
      } catch (err) {
        if (signal.aborted) return;
        if (err instanceof ConnectionLost || !job) {
          setError(getErrorMessage(err, '网络中断'));
        } else {
          const failed = await getJob(id, AbortSignal.any([signal, AbortSignal.timeout(10000)])).catch(() => null);
          if (signal.aborted) return;
          setFailedJob(failed ?? { ...job, draft_content: accumulated });
          const { message } = obs.captureStreamError(err, job.artifact === 'prd'
            ? { kind: 'prd', getStageRef: () => stage }
            : { fallback: '生成失败' });
          setError(err instanceof Error && !message.includes(err.message)
            ? message + ' · ' + err.message : message);
        }
        if (job) setViewState(reviewViewFor(job.artifact));
        else setViewState('form');
        obs.clearSteps();
      } finally {
        if (!signal.aborted) {
          obs.stopTimer();
          setActiveJobId(null);
          setIsJobRunning(false);
          setIsOptimizingJob(false);
          setStreamingContent('');
        }
      }
    }
    void subscribe(activeJobId);
    return () => {
      ac.abort();
      obs.stopTimer();
    };
    // 只在方案或任务标识改变时重建订阅，避免每次收到增量都重新连接。
  }, [activeJobId, sessionId, sessionLoadState]);

  async function start(sid: string | undefined, create: () => Promise<{ job_id: string }>) {
    if (!sid || starting.current || activeJobId || isJobRunning) return;
    starting.current = true;
    setIsJobRunning(true);
    setError('');
    try {
      const { job_id } = await create();
      if (owner.current === sid) setActiveJobId(job_id);
    } catch (err) {
      if (owner.current === sid) {
        setError(getErrorMessage(err, '创建任务失败'));
        setIsJobRunning(false);
      }
    } finally {
      if (owner.current === sid) starting.current = false;
    }
  }

  return {
    startPrd: (summary: RequirementsSummary, sid = sessionId) =>
      start(sid, () => createJob(sid!, 'prd', {
        requirements_summary: summary, conversation_messages: messagesForPayload(messages),
      })),
    startApiDocs: (prd: string, sid = sessionId) =>
      start(sid, () => createJob(sid!, 'api-docs', {
        prd_content: prd, conversation_messages: messagesForPayload(messages),
      })),
    startPrompts: (prd: string, api: string, sid = sessionId) =>
      start(sid, () => createJob(sid!, 'prompts', { prd_content: prd, api_docs_content: api })),
    startOptimize: (docType: DocType, content: string, instruction: string, context: string) =>
      start(sessionId, () => createJob(sessionId!, optimizeArtifactFor(docType), {
        doc_type: docType, current_content: content, instruction, context,
      })),
    retry: () => failedJob && start(sessionId, () => retryJob(failedJob.id)),
    failedJob,
    isJobRunning,
    isOptimizingJob,
  };
}

import type { Message, PrdReviewResult } from '../types';
import type { StructuredFormData } from '../types/structuredForm';
import {
  type EntryMode,
  type FormSubView,
  type RequirementsSummary,
  type V2SessionData,
  type V2ViewState,
} from '../services/sessionService';
import { entryModeToFormSubView } from './formSubView';
import { normalizeFormData } from './structuredFormTransform';
import { repairStaleViewState } from './v2ViewState';

export type SessionHydrationSetters = {
  setViewState: (v: V2ViewState) => void;
  setEntryMode: (v: EntryMode) => void;
  setFormSubView: (v: FormSubView) => void;
  setFormData: (v: StructuredFormData) => void;
  setRequirementsSummary: (v: RequirementsSummary | null) => void;
  setPendingSummary: (v: RequirementsSummary | null) => void;
  setMessages: (v: Message[]) => void;
  setConversationId: (v: string) => void;
  setPrdContent: (v: string) => void;
  setApiDocsContent: (v: string) => void;
  setPromptsContent: (v: string) => void;
  setManualPrdInput: (v: string) => void;
  setManualApiDocsInput: (v: string) => void;
  setPrdReviewResult: (v: PrdReviewResult | null) => void;
  setActiveJobId: (v: string | null | undefined) => void;
  setPrdBaselineConfirmed: (v: boolean) => void;
  setPrdBaselineConfirmedAt: (v: string | null) => void;
  setPrdBaselineVersionId: (v: string | null) => void;
  setPrdBaselineVersionNo: (v: number | null) => void;
  setPrdBaselineContentHash: (v: string | null) => void;
};

export function applySessionData(session: V2SessionData, setters: SessionHydrationSetters): void {
  if (session.viewState) setters.setViewState(repairStaleViewState(session));
  if (session.entryMode) setters.setEntryMode(session.entryMode);
  if (session.formSubView) {
    setters.setFormSubView(session.formSubView);
  } else if (session.entryMode) {
    setters.setFormSubView(entryModeToFormSubView(session.entryMode));
  }
  if (session.formData) setters.setFormData(normalizeFormData(session.formData));
  setters.setRequirementsSummary(session.requirementsSummary ?? null);
  if (session.pendingSummary !== undefined) setters.setPendingSummary(session.pendingSummary);
  setters.setMessages(session.messages ?? []);
  if (session.conversationId) setters.setConversationId(session.conversationId);
  setters.setPrdContent(session.prdContent ?? '');
  setters.setApiDocsContent(session.apiDocsContent ?? '');
  setters.setPromptsContent(session.promptsContent ?? '');
  setters.setManualPrdInput(session.manualPrdInput ?? '');
  setters.setManualApiDocsInput(session.manualApiDocsInput ?? '');
  setters.setPrdReviewResult(session.prdReviewResult ?? null);
  setters.setActiveJobId(session.activeJobId ?? null);
  setters.setPrdBaselineConfirmed(session.prdBaselineConfirmed ?? false);
  setters.setPrdBaselineConfirmedAt(session.prdBaselineConfirmedAt ?? null);
  setters.setPrdBaselineVersionId(session.prdBaselineVersionId ?? null);
  setters.setPrdBaselineVersionNo(session.prdBaselineVersionNo ?? null);
  setters.setPrdBaselineContentHash(session.prdBaselineContentHash ?? null);
}

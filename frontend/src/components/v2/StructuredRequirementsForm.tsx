import { MessageSquare } from 'lucide-react';
import MvpFeatureRowEditor from '../structured-form/MvpFeatureRowEditor';
import UiPageRowEditor from '../structured-form/UiPageRowEditor';
import FormTemplatePicker from '../structured-form/FormTemplatePicker';
import { getEvalFrozenCase } from '../../evals/frozenCases';
import { getTemplateById } from '../structured-form/formTemplates';
import {
  FieldError,
  FieldLabel,
  FormCollapsibleSection,
  SelectInput,
  TextArea,
  TextInput,
} from '../structured-form/formFields';
import type { StructuredFormData, StructuredFormErrors } from '../../types/structuredForm';
import type { MvpFeatureRow, UiPageRow } from '../../types/structuredForm';

export type StructuredRequirementsFormProps = {
  formData: StructuredFormData;
  formErrors: StructuredFormErrors;
  selectedTemplateId: string | null;
  selectedEvalCaseId: string | null;
  isTemplateFilled: boolean;
  hasFormContent: boolean;
  actionLocked: boolean;
  onBack: () => void;
  onFieldChange: (key: keyof StructuredFormData, value: string) => void;
  onMvpFeaturesChange: (rows: MvpFeatureRow[]) => void;
  onUiPagesChange: (rows: UiPageRow[]) => void;
  onSelectTemplate: (id: string) => void;
  onSelectEvalCase: (id: string) => void;
  onClearForm: () => void;
  onStartClarification: () => void;
};

export default function StructuredRequirementsForm({
  formData,
  formErrors,
  selectedTemplateId,
  selectedEvalCaseId,
  isTemplateFilled,
  hasFormContent,
  actionLocked,
  onBack,
  onFieldChange,
  onMvpFeaturesChange,
  onUiPagesChange,
  onSelectTemplate,
  onSelectEvalCase,
  onClearForm,
  onStartClarification,
}: StructuredRequirementsFormProps) {
  const filledEvalCase = selectedEvalCaseId ? getEvalFrozenCase(selectedEvalCaseId) : undefined;

  return (
    <>
      <div className="mb-6">
        <button
          type="button"
          onClick={onBack}
          className="mb-4 inline-flex items-center gap-1.5 text-sm text-slate-600 hover:text-slate-900"
        >
          ← 返回路径选择
        </button>
        <h1 className="text-2xl font-semibold text-slate-900">结构化需求录入</h1>
        <p className="mt-2 text-sm leading-relaxed text-slate-500">
          填写结构化表单后进入澄清对话，逐步生成 PRD 与下游文档。评测采集可点「评测冻结」一键填入后跳过澄清。
        </p>
        <div className="mt-3">
          <FormTemplatePicker
            selectedTemplateId={selectedTemplateId}
            selectedEvalCaseId={selectedEvalCaseId}
            onSelectTemplate={onSelectTemplate}
            onSelectEvalCase={onSelectEvalCase}
            onClear={onClearForm}
            hasFormContent={hasFormContent}
          />
          {filledEvalCase && (
            <p className="mt-2 text-xs text-amber-700">
              已填入评测冻结输入 {filledEvalCase.id}/{filledEvalCase.version}
              （含枚举与超限规则）。可跳过澄清直接生成 PRD。
            </p>
          )}
          {!filledEvalCase && isTemplateFilled && selectedTemplateId && (
            <p className="mt-2 text-xs text-slate-400">
              当前表单与「{getTemplateById(selectedTemplateId)?.label}」模板一致（行业模板不含评测级细规则）
            </p>
          )}
        </div>
      </div>

      <div className="w-full space-y-4">
        <FormCollapsibleSection title="产品与用户" description="名称、目标、用户与平台" defaultOpen>
          <div className="grid gap-5 lg:grid-cols-2">
            <div>
              <FieldLabel title="产品名称" />
              <TextInput
                invalid={!!formErrors.product_name}
                value={formData.product_name}
                onChange={(e) => onFieldChange('product_name', e.target.value)}
              />
              <FieldError message={formErrors.product_name} />
            </div>
            <div>
              <FieldLabel title="平台" />
              <SelectInput
                invalid={!!formErrors.platform}
                value={formData.platform}
                onChange={(e) => onFieldChange('platform', e.target.value)}
              >
                <option>网页应用（Web App）</option>
                <option>微信小程序</option>
                <option>App</option>
                <option>命令行工具（CLI）</option>
              </SelectInput>
              <FieldError message={formErrors.platform} />
            </div>
          </div>
          <div>
            <FieldLabel title="核心目标" hint="一句话写清楚产品解决什么问题" />
            <TextArea
              invalid={!!formErrors.product_goal}
              rows={3}
              value={formData.product_goal}
              onChange={(e) => onFieldChange('product_goal', e.target.value)}
            />
            <FieldError message={formErrors.product_goal} />
          </div>
          <div>
            <FieldLabel title="目标用户" hint="每行一个用户群体" />
            <TextArea
              invalid={!!formErrors.target_users}
              rows={4}
              placeholder={'微商\n销售\n自媒体从业者'}
              value={formData.target_users}
              onChange={(e) => onFieldChange('target_users', e.target.value)}
            />
            <FieldError message={formErrors.target_users} />
          </div>
        </FormCollapsibleSection>

        <FormCollapsibleSection title="功能与页面" description="MVP、页面结构与关键交互" defaultOpen>
          <div>
            <FieldLabel title="MVP 功能" hint="点击添加行，填写功能名称、描述与用户价值" />
            <MvpFeatureRowEditor
              rows={formData.mvp_features}
              onChange={onMvpFeaturesChange}
              error={formErrors.mvp_features}
            />
          </div>
          <div>
            <FieldLabel title="未来规划（v2+）" hint="每行一个功能" />
            <TextArea
              rows={4}
              value={formData.v2_features}
              onChange={(e) => onFieldChange('v2_features', e.target.value)}
            />
          </div>
          <div>
            <FieldLabel title="页面结构" hint="点击添加行，填写页面名称与主要模块" />
            <UiPageRowEditor
              rows={formData.ui_pages}
              onChange={onUiPagesChange}
              error={formErrors.ui_pages}
            />
          </div>
          <div>
            <FieldLabel title="关键交互" hint="每行一条关键流程或交互约束" />
            <TextArea
              rows={3}
              value={formData.interaction_notes}
              onChange={(e) => onFieldChange('interaction_notes', e.target.value)}
            />
          </div>
        </FormCollapsibleSection>

        <FormCollapsibleSection title="设计与体验" description="视觉主题与响应式要求" defaultOpen={false}>
          <div className="grid gap-5 sm:grid-cols-2">
            <div>
              <FieldLabel title="视觉主题" />
              <TextInput
                value={formData.design_theme}
                onChange={(e) => onFieldChange('design_theme', e.target.value)}
                placeholder="例如：科技感暗色"
              />
            </div>
            <div>
              <FieldLabel title="是否要求响应式" />
              <SelectInput
                value={formData.responsive}
                onChange={(e) => onFieldChange('responsive', e.target.value)}
              >
                <option>需要</option>
                <option>不需要</option>
              </SelectInput>
            </div>
          </div>
        </FormCollapsibleSection>

        <FormCollapsibleSection title="技术约束" description="认证、存储、前后端与部署" defaultOpen={false}>
          <div className="grid gap-5 sm:grid-cols-2">
            <div>
              <FieldLabel title="用户认证" />
              <SelectInput value={formData.auth} onChange={(e) => onFieldChange('auth', e.target.value)}>
                <option>待确认</option>
                <option>需要登录</option>
                <option>不需要登录</option>
                <option>部分功能需要登录</option>
              </SelectInput>
            </div>
            <div>
              <FieldLabel title="数据存储" />
              <SelectInput value={formData.database} onChange={(e) => onFieldChange('database', e.target.value)}>
                <option>待确认</option>
                <option>需要数据库</option>
                <option>不需要数据库</option>
                <option>本地存储即可</option>
              </SelectInput>
            </div>
          </div>
          <div className="grid gap-5 lg:grid-cols-2">
            <div>
              <FieldLabel title="前端技术约束" />
              <TextInput
                value={formData.frontend}
                onChange={(e) => onFieldChange('frontend', e.target.value)}
                placeholder="例如：React + TypeScript"
              />
            </div>
            <div>
              <FieldLabel title="后端技术约束" />
              <TextInput
                value={formData.backend}
                onChange={(e) => onFieldChange('backend', e.target.value)}
                placeholder="例如：Serverless Function"
              />
            </div>
          </div>
          <div className="grid gap-5 lg:grid-cols-2">
            <div>
              <FieldLabel title="部署方式" />
              <TextInput
                value={formData.deployment}
                onChange={(e) => onFieldChange('deployment', e.target.value)}
                placeholder="例如：Vercel + Serverless"
              />
            </div>
            <div>
              <FieldLabel title="LLM 使用说明" />
              <TextArea
                rows={3}
                value={formData.llm_usage}
                onChange={(e) => onFieldChange('llm_usage', e.target.value)}
                placeholder="例如：调用大模型一次生成 3 条朋友圈文案"
              />
            </div>
          </div>
        </FormCollapsibleSection>

        <FormCollapsibleSection title="非功能与范围" description="安全、性能、可用性与本期边界" defaultOpen={false}>
          <div className="grid gap-5 lg:grid-cols-3">
            <div>
              <FieldLabel title="安全要求" hint="每行一条" />
              <TextArea
                rows={4}
                value={formData.security_requirements}
                onChange={(e) => onFieldChange('security_requirements', e.target.value)}
              />
            </div>
            <div>
              <FieldLabel title="性能要求" hint="每行一条" />
              <TextArea
                rows={4}
                value={formData.performance_requirements}
                onChange={(e) => onFieldChange('performance_requirements', e.target.value)}
              />
            </div>
            <div>
              <FieldLabel title="可用性要求" hint="每行一条" />
              <TextArea
                rows={4}
                value={formData.usability_requirements}
                onChange={(e) => onFieldChange('usability_requirements', e.target.value)}
              />
            </div>
          </div>
          <div className="grid gap-5 lg:grid-cols-2">
            <div>
              <FieldLabel title="在范围内" hint="每行一条" />
              <TextArea
                invalid={!!formErrors.in_scope}
                rows={4}
                value={formData.in_scope}
                onChange={(e) => onFieldChange('in_scope', e.target.value)}
              />
              <FieldError message={formErrors.in_scope} />
            </div>
            <div>
              <FieldLabel title="不在范围内（本期）" hint="每行一条" />
              <TextArea
                invalid={!!formErrors.out_of_scope}
                rows={4}
                value={formData.out_of_scope}
                onChange={(e) => onFieldChange('out_of_scope', e.target.value)}
              />
              <FieldError message={formErrors.out_of_scope} />
            </div>
          </div>
        </FormCollapsibleSection>
      </div>

      <div className="mt-6 flex flex-col gap-3 border-t border-slate-200 pt-6 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-slate-500">填写完成后进入澄清对话，AI 将围绕结构化摘要补齐缺失信息。</p>
        <button
          type="button"
          onClick={onStartClarification}
          disabled={actionLocked}
          className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-slate-900 px-6 py-3 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-slate-800 disabled:opacity-50"
        >
          <MessageSquare className="h-4 w-4" />
          开始澄清对话
        </button>
      </div>
    </>
  );
}

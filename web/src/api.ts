import type { RunDetail, RunSummary } from './types';
import type { WorkflowDetail, WorkflowJob } from './Workflows';
import type { PipelineStudy, PipelineSummary } from './Pipeline';

export function listPipelineStudies(signal?: AbortSignal) {
  return request<{ studies: PipelineSummary[]; default_id: string | null }>('/api/pipeline', { signal });
}

export function getPipelineStudy(id: string, signal?: AbortSignal) {
  return request<PipelineStudy>(`/api/pipeline/${encodeURIComponent(id)}`, { signal });
}

export interface SchoolConfiguration {
  configured: boolean; default_model: string; provider: string; base_url: string;
}
export interface SchoolCheck {
  models: string[]; selected_model: string; model_available: boolean;
  probe: { status: string; model: string; input_tokens: number; output_tokens: number } | null;
}
export function getSchoolConfiguration(): Promise<SchoolConfiguration> {
  return request('/api/hkust');
}
export function checkSchool(model: string, probe: boolean): Promise<SchoolCheck> {
  return request('/api/hkust/check', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ model, probe }) });
}

export function listWorkflows(): Promise<WorkflowJob[]> {
  return request<{ jobs: WorkflowJob[] }>('/api/workflows').then((data) => data.jobs);
}

export function getWorkflow(id: string): Promise<WorkflowDetail> {
  return request(`/api/workflows/${encodeURIComponent(id)}`);
}

export function launchWorkflow(payload: {
  request_id: string; mode: 'demo' | 'local' | 'market' | 'hkust'; idea: string; model?: string;
  train_start: string | null; validation_start: string | null; validation_end: string | null;
}): Promise<{ job_id: string; reused: boolean }> {
  return request('/api/workflows', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    const text = await response.text();
    let message = text;
    try {
      const value = JSON.parse(text);
      if (typeof value.error === 'string') message = value.error;
    } catch { /* Preserve non-JSON server errors. */ }
    throw new Error(message || `${response.status} ${response.statusText}`);
  }
  return response.json() as Promise<T>;
}

export function listRuns(): Promise<RunSummary[]> {
  return request<{ runs: RunSummary[] }>('/api/runs').then((data) => data.runs);
}

export function getRun(id: string): Promise<RunDetail> {
  return request<RunDetail>(`/api/runs/${encodeURIComponent(id)}`);
}

export function evaluatePlan(
  id: string,
  planId: string,
): Promise<{ report: Record<string, any>; bundle: Record<string, any> }> {
  return request(`/api/runs/${encodeURIComponent(id)}/evaluate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ plan_id: planId }),
  });
}

export function listBenchmarks(): Promise<{ benchmarks: import('./types').BenchmarkRun[] }> {
  return request('/api/benchmarks');
}

export function listFactors(): Promise<{ factors: import('./types').FactorEntry[] }> {
  return request('/api/factors');
}

export function saveFactor(
  runId: string,
  planId: string,
  name?: string,
  status: string = 'candidate',
): Promise<{ factor: import('./types').FactorEntry; created: boolean }> {
  return request('/api/factors', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ run_id: runId, plan_id: planId, name, status }),
  });
}

export function removeFactor(factorId: string): Promise<{ removed: boolean }> {
  return request(`/api/factors/${encodeURIComponent(factorId)}`, { method: 'DELETE' });
}

export function launchRun(payload: {
  idea?: string;
  train_start?: string;
  validation_start?: string;
  validation_end?: string;
  max_candidates?: number;
  max_rounds?: number;
}): Promise<{ run_id: string; pid: number }> {
  return request('/api/launch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

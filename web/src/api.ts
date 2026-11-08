import type { RunDetail, RunSummary } from './types';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `${response.status} ${response.statusText}`);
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

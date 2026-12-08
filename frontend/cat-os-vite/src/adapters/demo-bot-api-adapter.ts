/**
 * OKX Demo Bot workspace API adapter (catos/demo_bot_view.py + catos/demo_bot_control.py).
 */
import type {
  DemoBotDeployableDTO,
  DemoBotOverviewDTO,
  DemoBotPreflightDTO,
  DemoBotRevokeResponseDTO,
  DemoBotRunDetailDTO,
  DemoBotStartResponseDTO,
  DemoBotStopResponseDTO,
  DeploymentProfileDTO,
} from '@/contracts/demo-bot';
import { newRequestId } from '@/adapters/simulation-api-adapter';
import { getCached, invalidateCache, swrFetch } from '@/lib/swr-cache';

export interface DemoBotErrorMeta {
  status?: number;
  stop_reason?: string | null;
  stop_hint?: string | null;
  log_tail?: string | null;
  approval_id?: string | null;
  approval_created?: boolean;
}

export type DemoBotResult<T> =
  | { ok: true; data: T }
  | { ok: false; error: string; meta?: DemoBotErrorMeta };

interface DemoIdentity {
  instanceId: string;
  buildId: string;
}

let cachedIdentity: DemoIdentity | null = null;

function rememberHeaders(res: Response) {
  const instanceId = res.headers.get('X-CatOS-Instance');
  const buildId = res.headers.get('X-CatOS-Build');
  if (instanceId && buildId) {
    cachedIdentity = { instanceId, buildId };
  }
}

async function parseError(res: Response): Promise<{ ok: false; error: string; meta: DemoBotErrorMeta }> {
  let detail = `http_${res.status}`;
  const meta: DemoBotErrorMeta = { status: res.status };
  try {
    const body = await res.json();
    if (body && typeof body === 'object') {
      if (typeof body.detail === 'string') detail = body.detail;
      if (typeof body.stop_reason === 'string') meta.stop_reason = body.stop_reason;
      if (typeof body.stop_hint === 'string') meta.stop_hint = body.stop_hint;
      if (typeof body.log_tail === 'string') meta.log_tail = body.log_tail;
      if (typeof body.approval_id === 'string') meta.approval_id = body.approval_id;
      if (typeof body.approval_created === 'boolean') meta.approval_created = body.approval_created;
    }
  } catch {
    // Non-JSON error body
  }
  return { ok: false, error: detail, meta };
}

async function getJson<T>(url: string, signal?: AbortSignal): Promise<DemoBotResult<T>> {
  try {
    const res = await fetch(url, { headers: { Accept: 'application/json' }, signal });
    rememberHeaders(res);
    if (!res.ok) return parseError(res);
    const data = await res.json();
    if (data?.contract !== 'catos.demo-bot.v1') return { ok: false, error: 'contract_mismatch' };
    if (typeof data.instance_id === 'string' && typeof data.build_id === 'string') {
      cachedIdentity = { instanceId: data.instance_id, buildId: data.build_id };
    }
    return { ok: true, data };
  } catch (error) {
    if ((error as Error)?.name === 'AbortError') return { ok: false, error: 'aborted' };
    return { ok: false, error: 'network_error' };
  }
}

async function ensureIdentity(signal?: AbortSignal): Promise<DemoIdentity | null> {
  if (cachedIdentity) return cachedIdentity;
  const loaded = await fetchDemoBotDeployable(signal);
  if (loaded.ok) {
    cachedIdentity = { instanceId: loaded.data.instance_id, buildId: loaded.data.build_id };
    return cachedIdentity;
  }
  return null;
}

async function postJson<T>(
  url: string,
  payload: Record<string, unknown>,
  { bound = true, signal }: { bound?: boolean; signal?: AbortSignal } = {},
): Promise<DemoBotResult<T>> {
  const headers: Record<string, string> = {
    Accept: 'application/json',
    'Content-Type': 'application/json',
  };
  if (bound) {
    const identity = await ensureIdentity(signal);
    if (!identity) return { ok: false, error: 'network_error' };
    headers['X-CatOS-Instance'] = identity.instanceId;
    headers['X-CatOS-Build'] = identity.buildId;
  }
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers,
      body: JSON.stringify(payload),
      signal,
    });
    rememberHeaders(res);
    if (!res.ok) return parseError(res);
    const data = await res.json();
    if (data?.contract !== 'catos.demo-bot.v1') return { ok: false, error: 'contract_mismatch' };
    return { ok: true, data };
  } catch (error) {
    if ((error as Error)?.name === 'AbortError') return { ok: false, error: 'aborted' };
    return { ok: false, error: 'network_error' };
  }
}

export function getCachedDemoBotOverview(): DemoBotOverviewDTO | undefined {
  return getCached<DemoBotOverviewDTO>('demo-bot:overview');
}

export function getCachedDemoBotDeployable(): DemoBotDeployableDTO | undefined {
  return getCached<DemoBotDeployableDTO>('demo-bot:deployable');
}

async function cachedDemoGet<T>(
  key: string,
  url: string,
  ttlMs: number,
  signal?: AbortSignal,
  force = false,
): Promise<DemoBotResult<T>> {
  try {
    const data = await swrFetch<T>(
      key,
      async () => {
        const res = await getJson<T>(url);
        if (!res.ok) throw res;
        return res.data;
      },
      { ttlMs, force, signal },
    );
    return { ok: true, data };
  } catch (err) {
    if ((err as Error)?.name === 'AbortError') return { ok: false, error: 'aborted' };
    if (err && typeof err === 'object' && 'ok' in err && (err as { ok: unknown }).ok === false) {
      return err as DemoBotResult<T>;
    }
    return { ok: false, error: 'network_error' };
  }
}

export function fetchDemoBotOverview(signal?: AbortSignal, force = false): Promise<DemoBotResult<DemoBotOverviewDTO>> {
  return cachedDemoGet<DemoBotOverviewDTO>('demo-bot:overview', '/api/workspace/demo-bot', 5_000, signal, force);
}

export async function fetchDemoBotRun(runId: string, signal?: AbortSignal): Promise<DemoBotResult<DemoBotRunDetailDTO>> {
  const result = await getJson<{ contract: string; run: DemoBotRunDetailDTO }>(
    `/api/workspace/demo-bot/runs/${encodeURIComponent(runId)}`,
    signal,
  );
  return result.ok ? { ok: true, data: result.data.run } : result;
}

export function fetchDemoBotDeployable(signal?: AbortSignal, force = false): Promise<DemoBotResult<DemoBotDeployableDTO>> {
  return cachedDemoGet<DemoBotDeployableDTO>('demo-bot:deployable', '/api/workspace/demo-bot/deployable', 30_000, signal, force);
}

export function runDemoBotPreflight(
  profile: DeploymentProfileDTO,
  disasterStopPct: string,
  signal?: AbortSignal,
): Promise<DemoBotResult<DemoBotPreflightDTO>> {
  return postJson<DemoBotPreflightDTO>(
    '/api/workspace/demo-bot/preflight',
    { profile, disaster_stop_pct: disasterStopPct },
    { bound: false, signal },
  );
}

export async function approveAndStartDemoBot(
  params: { preflightToken: string; confirm: string; requestId?: string },
  signal?: AbortSignal,
): Promise<DemoBotResult<DemoBotStartResponseDTO>> {
  const res = await postJson<DemoBotStartResponseDTO>(
    '/api/workspace/demo-bot/approve-and-start',
    {
      request_id: params.requestId ?? newRequestId(),
      preflight_token: params.preflightToken,
      confirm: params.confirm,
    },
    { bound: true, signal },
  );
  if (res.ok) invalidateCache('demo-bot:');
  return res;
}

export async function stopDemoBotRun(
  runId: string,
  requestId?: string,
  signal?: AbortSignal,
): Promise<DemoBotResult<DemoBotStopResponseDTO>> {
  const res = await postJson<DemoBotStopResponseDTO>(
    `/api/workspace/demo-bot/runs/${encodeURIComponent(runId)}/stop`,
    { request_id: requestId ?? newRequestId() },
    { bound: true, signal },
  );
  if (res.ok) invalidateCache('demo-bot:');
  return res;
}

export async function revokeDemoBotApproval(
  approvalId: string,
  confirm: string,
  requestId?: string,
  signal?: AbortSignal,
): Promise<DemoBotResult<DemoBotRevokeResponseDTO>> {
  const res = await postJson<DemoBotRevokeResponseDTO>(
    `/api/workspace/demo-bot/approvals/${encodeURIComponent(approvalId)}/revoke`,
    { request_id: requestId ?? newRequestId(), confirm },
    { bound: true, signal },
  );
  if (res.ok) invalidateCache('demo-bot:');
  return res;
}

import {
  AgentQueryResult,
  TowerImportResponse,
  TowerSummary,
  TowerRecord,
  LocationProfile,
  CompanionsResult,
  ResultPage,
  IpdrAnalysisSummary,
  IpdrEventFilter,
  VoipSignature,
  DestinationOwners,
  IpOwner,
  ImportChoice,
  ImportJob,
  LegacyRecords,
  FilterOptions,
  AreaCentre,
  AreaQuery,
  AreaTower,
  AreaNumbers,
  SharedGroup,
  IdentityProfile,
  CommonPlaces,
  TowerMatrix,
  IpResolution,
  Counterparts,
  RelayEvidence,
  CaseInfo,
  Suspect,
} from '../types/forensic';

const API_BASE_URL = 'http://localhost:8001/api/v1';

async function getJson<T>(path: string, params: URLSearchParams, fallback: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}?${params}`);
  if (!response.ok) throw await errorFrom(response, fallback);
  return response.json();
}

async function postJson<T>(path: string, body: unknown, fallback: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await errorFrom(response, fallback);
  return response.json();
}

// ---- Cases ----

export const getCases = async () =>
  (await getJson<{ cases: CaseInfo[] }>('/cases', new URLSearchParams(), 'Could not load the cases')).cases;
export const addCase = (caseId: string, title: string) =>
  postJson<CaseInfo>('/cases', { case_id: caseId, title }, 'Could not add the case');
export const getSuspects = async (caseId: string) =>
  (await getJson<{ suspects: Suspect[] }>('/cases/suspects', new URLSearchParams({ case_id: caseId }), 'Could not load the suspect numbers')).suspects;

// ---- File imports ----

/**
 * Send one file and queue its import. XMLHttpRequest, because fetch does not
 * report upload progress. The file is streamed from disk, also at 2 GB.
 */
export function uploadImportFile(
  caseId: string,
  choice: ImportChoice,
  file: File,
  onProgress: (fraction: number) => void
): Promise<ImportJob> {
  const params = new URLSearchParams({ case_id: caseId, filename: file.name, ...choice });
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_BASE_URL}/ingest/jobs?${params}`);
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new Error('The upload was interrupted. Is the server running?'));
    xhr.onload = () => {
      let data: any = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        // not JSON: handled below
      }
      if (xhr.status >= 200 && xhr.status < 300 && data) resolve(data);
      else reject(new Error(typeof data?.detail === 'string' ? data.detail : `Upload failed (HTTP ${xhr.status})`));
    };
    xhr.send(file);
  });
}

export async function getImportJobs(caseId: string): Promise<ImportJob[]> {
  const params = new URLSearchParams({ case_id: caseId });
  return (await getJson<{ jobs: ImportJob[] }>('/ingest/jobs', params, 'Could not load the imports')).jobs;
}

export const confirmImport = (jobId: string, choice: ImportChoice) =>
  postJson<ImportJob>(`/ingest/jobs/${jobId}/confirm`, choice, 'Could not start the import');
export const retryImport = (jobId: string) =>
  postJson<ImportJob>(`/ingest/jobs/${jobId}/retry`, {}, 'Could not try again');
export const cancelImport = (jobId: string) =>
  postJson<ImportJob>(`/ingest/jobs/${jobId}/cancel`, {}, 'Could not cancel');

export const getLegacyRecords = (caseId: string) =>
  getJson<LegacyRecords>('/ingest/legacy', new URLSearchParams({ case_id: caseId }), 'Could not check the case');

/** expected: the number of records shown to the officer; the server refuses when it changed. */
export async function deleteLegacyRecords(caseId: string, expected: number): Promise<void> {
  const params = new URLSearchParams({ case_id: caseId, expected_records: String(expected) });
  const response = await fetch(`${API_BASE_URL}/ingest/legacy?${params}`, { method: 'DELETE' });
  if (!response.ok) throw await errorFrom(response, 'Could not delete the old records');
}

export async function queryLocalAgent(
  caseId: string,
  prompt: string
): Promise<AgentQueryResult> {
  const response = await fetch(`${API_BASE_URL}/agent/query`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ case_id: caseId, prompt }),
  });

  if (!response.ok) {
    const errorData = await response.json();
    throw new Error(errorData.detail || 'Agent query failed');
  }

  return response.json();
}

/** More rows of a large AI query result (Data Grid infinite scroll). */
export async function getResultPage(queryId: string, offset: number, limit: number): Promise<ResultPage> {
  const params = new URLSearchParams({ offset: String(offset), limit: String(limit) });
  const response = await fetch(`${API_BASE_URL}/agent/results/${encodeURIComponent(queryId)}?${params}`);
  if (!response.ok) throw await errorFrom(response, 'Could not load more rows');
  return response.json();
}

async function errorFrom(response: Response, fallback: string): Promise<Error> {
  try {
    const data = await response.json();
    // Validation errors come as a list of {msg}
    const detail = Array.isArray(data.detail) ? data.detail.map((d: any) => d.msg).join('; ') : data.detail;
    return new Error(detail || fallback);
  } catch {
    return new Error(`${fallback} (HTTP ${response.status})`);
  }
}

/** Import cell-tower master files (not linked to a case). */
export async function importTowerFiles(files: File[]): Promise<TowerImportResponse> {
  const formData = new FormData();
  files.forEach((f) => formData.append('files', f));
  const response = await fetch(`${API_BASE_URL}/towers/import`, { method: 'POST', body: formData });
  if (!response.ok) throw await errorFrom(response, 'Tower import failed');
  return response.json();
}

export async function getTowerSummary(): Promise<TowerSummary> {
  const response = await fetch(`${API_BASE_URL}/towers/summary`);
  if (!response.ok) throw await errorFrom(response, 'Could not load tower summary');
  return response.json();
}

/** Returns null when the cell ID is not in the tower master. */
export async function lookupTower(cellId: string): Promise<TowerRecord | null> {
  const response = await fetch(`${API_BASE_URL}/towers/lookup/${encodeURIComponent(cellId.trim())}`);
  if (response.status === 404) return null;
  if (!response.ok) throw await errorFrom(response, 'Tower lookup failed');
  return response.json();
}

function locationParams(caseId: string, number: string, from?: string, to?: string): URLSearchParams {
  const params = new URLSearchParams({ case_id: caseId, number });
  if (from) params.set('from', from);
  if (to) params.set('to', to);
  return params;
}

/** Movement trail, towers, last location, night stay and day location of a number. */
export async function getLocationProfile(
  caseId: string,
  number: string,
  from?: string,
  to?: string
): Promise<LocationProfile> {
  const response = await fetch(`${API_BASE_URL}/locations/profile?${locationParams(caseId, number, from, to)}`);
  if (!response.ok) throw await errorFrom(response, 'Location lookup failed');
  return response.json();
}

/** Numbers seen on the same tower as the target within +/- windowMinutes. */
export async function getCompanions(
  caseId: string,
  number: string,
  windowMinutes: number,
  from?: string,
  to?: string
): Promise<CompanionsResult> {
  const params = locationParams(caseId, number, from, to);
  params.set('window_minutes', String(windowMinutes));
  const response = await fetch(`${API_BASE_URL}/locations/companions?${params}`);
  if (!response.ok) throw await errorFrom(response, 'Companion search failed');
  return response.json();
}

// ---- IPDR calling-app analysis ----

/** Classify the case's IPDR records by calling / messaging app (replaces the previous result). */
export async function analyseIpdr(caseId: string): Promise<IpdrAnalysisSummary> {
  const response = await fetch(`${API_BASE_URL}/ipdr/analyse`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ case_id: caseId }),
  });
  if (!response.ok) throw await errorFrom(response, 'IPDR analysis failed');
  return response.json();
}

/** The case's last analysis result. */
export async function getIpdrSummary(caseId: string): Promise<IpdrAnalysisSummary> {
  const response = await fetch(`${API_BASE_URL}/ipdr/summary?${new URLSearchParams({ case_id: caseId })}`);
  if (!response.ok) throw await errorFrom(response, 'Could not load the IPDR analysis');
  return response.json();
}

/** App records for the Data Grid (same shape as an AI query result, paged the same way). */
export async function getIpdrEvents(caseId: string, filter: IpdrEventFilter): Promise<AgentQueryResult> {
  const params = new URLSearchParams({ case_id: caseId });
  if (filter.app) params.set('app', filter.app);
  if (filter.category) params.set('category', filter.category);
  if (filter.msisdn) params.set('msisdn', filter.msisdn);
  const response = await fetch(`${API_BASE_URL}/ipdr/events?${params}`);
  if (!response.ok) throw await errorFrom(response, 'Could not load app records');
  return response.json();
}

export async function getIpdrSignatures(): Promise<VoipSignature[]> {
  const response = await fetch(`${API_BASE_URL}/ipdr/signatures`);
  if (!response.ok) throw await errorFrom(response, 'Could not load app signatures');
  return (await response.json()).signatures;
}

// ---- Who owns a destination IP ----

/** Who the case's IPDR records talk to, per owning network; ownerType filters by type. */
export async function getDestinationOwners(caseId: string, ownerType?: string): Promise<DestinationOwners> {
  const params = new URLSearchParams({ case_id: caseId });
  if (ownerType !== undefined) params.set('owner_type', ownerType);
  const response = await fetch(`${API_BASE_URL}/ipdr/destinations?${params}`);
  if (!response.ok) throw await errorFrom(response, 'Could not load destination owners');
  return response.json();
}

export async function lookupIpOwner(ip: string): Promise<IpOwner> {
  const response = await fetch(`${API_BASE_URL}/ipdr/ip-owner?${new URLSearchParams({ ip: ip.trim() })}`);
  if (!response.ok) throw await errorFrom(response, 'IP lookup failed');
  return response.json();
}

// ---- Area search ----

export const getFilterOptions = (caseId: string) =>
  getJson<FilterOptions>('/area/filter-options', new URLSearchParams({ case_id: caseId }), 'Could not load the filters');
export const findAreaCentre = (body: { case_id: string; cell_id?: string; number?: string; at?: string }) =>
  postJson<AreaCentre>('/area/centre', body, 'Could not find the place');
export const searchAreaTowers = (query: AreaQuery) =>
  postJson<{ towers: AreaTower[]; truncated: boolean }>('/area/towers', query, 'Tower search failed');
export const searchAreaNumbers = (query: AreaQuery) =>
  postJson<AreaNumbers>('/area/numbers', query, 'Area search failed');
export const getAreaEvents = (query: AreaQuery, number?: string) =>
  postJson<AgentQueryResult>('/area/events', { ...query, number }, 'Could not load the records');

// ---- Numbers and IMEIs ----

export const getSharedGroups = (caseId: string, by: 'imeis' | 'numbers') =>
  getJson<{ groups: SharedGroup[]; truncated: boolean }>(
    `/identity/shared-${by}`,
    new URLSearchParams({ case_id: caseId }),
    'Search failed'
  );
export const getIdentityProfile = (caseId: string, values: string[]) =>
  getJson<IdentityProfile>(
    '/identity/profile',
    new URLSearchParams([['case_id', caseId], ...values.map((v) => ['value', v])]),
    'Search failed'
  );
export const getCommonPlaces = (caseId: string, numbers: string[], windowMinutes: number) =>
  postJson<CommonPlaces>(
    '/locations/common',
    { case_id: caseId, numbers, window_minutes: windowMinutes },
    'Search failed'
  );
export const getTowerMatrix = (caseId: string, cells: string[], from: string, to: string, minTowers: number) =>
  postJson<TowerMatrix>(
    '/analytics/matrix',
    { case_id: caseId, cell_ids: cells, time_start: from, time_end: to, min_towers: minTowers },
    'Search failed'
  );

// ---- IP addresses ----

export function resolveIp(caseId: string, ip: string, port: string, time: string): Promise<IpResolution> {
  const params = new URLSearchParams({ case_id: caseId, ip: ip.trim(), time });
  if (port.trim()) params.set('port', port.trim());
  return getJson('/ipdr/resolve', params, 'IP search failed');
}
export const getCounterparts = (caseId: string) =>
  getJson<Counterparts>('/ipdr/counterparts', new URLSearchParams({ case_id: caseId }), 'Could not load the other parties');
export const getRelayEvidence = (caseId: string) =>
  getJson<RelayEvidence>('/ipdr/relay-evidence', new URLSearchParams({ case_id: caseId }), 'Could not load the relay list');

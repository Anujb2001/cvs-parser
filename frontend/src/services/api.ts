import {
  UploadResponse,
  AgentQueryResult,
  FileCategory,
  OperatorType,
  SourceType,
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
} from '../types/forensic';

const API_BASE_URL = 'http://localhost:8001/api/v1';

export async function uploadTelecomFile(
  caseId: string,
  fileType: FileCategory,
  operator: OperatorType,
  sourceType: SourceType,
  files: File[]
): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append('case_id', caseId);
  formData.append('file_type', fileType);
  formData.append('operator', operator);
  formData.append('source_type', sourceType);
  files.forEach((f) => formData.append('files', f));

  const response = await fetch(`${API_BASE_URL}/ingest/upload`, {
    method: 'POST',
    body: formData,
  });

  if (!response.ok) {
    const errorData = await response.json();
    throw new Error(errorData.detail || 'Upload failed');
  }

  return response.json();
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
    return new Error(data.detail || fallback);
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

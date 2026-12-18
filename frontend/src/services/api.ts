import {
  UploadResponse,
  AgentQueryResult,
  FileCategory,
  OperatorType,
  SourceType,
  TowerImportResponse,
  TowerSummary,
  TowerRecord,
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

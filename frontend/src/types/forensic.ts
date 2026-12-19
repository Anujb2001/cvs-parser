export type OperatorType = 'AIRTEL' | 'JIO' | 'VI';
export type FileCategory = 'CDR' | 'IPDR' | 'GPRS';
// MOBILE: data for one suspect number. DUMP: tower dump (all numbers on a cell ID).
export type SourceType = 'MOBILE' | 'DUMP';

export interface UploadFileResult {
  filename: string;
  status: 'SUCCESS' | 'FAILED';
  rows_in_file?: number;
  /** New records inserted. */
  rows_ingested?: number;
  /** Records already stored for the same case: not inserted again. */
  duplicates_ignored?: number;
  located?: LocationCounts;
  error?: string;
}

export interface UploadResponse {
  status: 'SUCCESS' | 'PARTIAL';
  case_id: string;
  file_type: FileCategory;
  source_type: SourceType;
  filename: string;
  rows_ingested: number;
  duplicates_ignored: number;
  files: UploadFileResult[];
}

export interface AgentQueryResult {
  status: string;
  generated_sql: string;
  columns: string[];
  rows: any[][];
}

export interface ForensicRecord {
  msisdn: string;
  imei: string;
  imsi: string;
  operator: string;
  public_ip?: string;
  dest_ip?: string;
  timestamp: string;
  cell_id?: string;
}
// ---- Cell-tower master (independent of cases) ----

export interface LocationCounts {
  from_file: number;
  from_tower_db: number;
  missing: number;
}

export interface TowerImportFileResult {
  filename: string;
  status: 'SUCCESS' | 'FAILED';
  error?: string;
  sheet?: string;
  rows_read?: number;
  towers?: number;
  recovered?: number;
  duplicates?: number;
  rejected?: Record<string, number>;
  rejected_examples?: string[];
  operators?: string[];
  circles?: string[];
  added?: number;
  updated?: number;
  relocated?: number;
  status_changed?: number;
  kept_not_in_file?: number;
}

export interface TowerImportResponse {
  status: 'SUCCESS' | 'PARTIAL';
  files: TowerImportFileResult[];
  /** Stored records per table being given a location (runs in the background). */
  records_located: Partial<Record<'cdr' | 'ipdr' | 'gprs', number>>;
  location_error: string | null;
}

export interface TowerSummaryGroup {
  operator: string;
  circle: string;
  towers: number;
  decommissioned: number;
  last_imported_at: string | null;
  last_file: string | null;
}

export interface TowerSummary {
  total: number;
  groups: TowerSummaryGroup[];
}

export interface TowerRecord {
  cell_id: string;
  operator: string;
  circle: string | null;
  town: string | null;
  site_name: string | null;
  site_address: string | null;
  landmark: string | null;
  latitude: number;
  longitude: number;
  azimuth: number | null;
  status: string | null;
  status_changed_at: string | null;
  source_file: string | null;
  first_imported_at: string | null;
  last_imported_at: string | null;
}

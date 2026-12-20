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
  /** SQL: answered by the LLM. LOCATION: a location question answered by the fixed location queries. */
  kind?: 'SQL' | 'LOCATION';
  generated_sql: string;
  columns: string[];
  /** The first page of rows; fetch the rest with query_id. */
  rows: any[][];
  /** Set when the server holds more rows than `rows`: page with getResultPage(). */
  query_id?: string | null;
  /** Rows in the whole result. */
  total_rows?: number;
  /** The result hit the server's row cap: there may be more matching records. */
  truncated?: boolean;
  location?: LocationAnswer;
}

export interface ResultPage {
  query_id: string;
  offset: number;
  rows: any[][];
  total_rows: number;
}

// ---- Locations of a mobile number (Map tab) ----

/** What the map shows: movement trail, last location, night stay, day location or companions. */
export type LocationMode = 'trail' | 'last' | 'night' | 'day' | 'companions';

/** A location question asked in the AI query bar. */
export interface LocationAnswer {
  mode: LocationMode;
  number: string;
  other_numbers: string[];
  time_from: string | null;
  time_to: string | null;
  /** E.g. a date in the question that could not be applied. */
  note: string | null;
  profile: LocationProfile;
}

export interface LocationPlace {
  cell: string;
  lat: number;
  lon: number;
  address: string | null;
  town: string | null;
}

export interface LocationTower {
  cell: string;
  /** null when the cell is not in the tower master. */
  lat: number | null;
  lon: number | null;
  events: number;
  /** Records between 11 PM and 6 AM, and on how many different nights. */
  night_events: number;
  nights: number;
  /** Records between 9 AM and 6 PM, and on how many different days. */
  day_events: number;
  days: number;
  first_seen: string;
  last_seen: string;
  operators: string[];
  address: string | null;
  town: string | null;
  site_name: string | null;
  azimuth: number | null;
  in_master: boolean;
}

export interface LocationEvent {
  ts: string;
  record_type: FileCategory;
  source_type: SourceType;
  operator: string;
  activity: string;
  other_party: string;
  duration: number;
  cell: string;
  lat: number | null;
  lon: number | null;
  imei: string;
  file_id: string;
}

export interface LocationProfile {
  status: string;
  case_id: string;
  number: string;
  time_from: string | null;
  time_to: string | null;
  summary: {
    events: number;
    events_located: number;
    towers: number;
    towers_unlocated: number;
    first_seen: string | null;
    last_seen: string | null;
    last_location: (LocationPlace & { ts: string }) | null;
    night_stay: LocationPlace | null;
    day_location: LocationPlace | null;
    operators: string[];
  };
  /** Most used first. */
  towers: LocationTower[];
  unlocated_cells: string[];
  /** In time order, at most 5000. */
  events: LocationEvent[];
  events_truncated: boolean;
}

export interface Companion {
  number: string;
  shared_towers: number;
  /** Target records that had this number on the same tower within the window. */
  meetings: number;
  first_seen: string;
  last_seen: string;
  cells: string[];
  operators: string[];
}

export interface CompanionsResult {
  status: string;
  number: string;
  window_minutes: number;
  companions: Companion[];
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

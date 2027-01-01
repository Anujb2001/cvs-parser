export type OperatorType = 'AIRTEL' | 'JIO' | 'VI';
export type FileCategory = 'CDR' | 'IPDR' | 'GPRS';
// MOBILE: data for one suspect number. DUMP: tower dump (all numbers on a cell ID).
// APPDUMP: app dump (all numbers that contacted one destination IP).
export type SourceType = 'MOBILE' | 'DUMP' | 'APPDUMP';

// ---- File imports (run in the background by the import worker) ----

export type ImportState = 'NEEDS_CONFIRM' | 'WAITING' | 'READING' | 'SAVING' | 'DONE' | 'FAILED' | 'CANCELLED';

export interface ImportChoice {
  operator: string;
  file_type: FileCategory;
  source_type: SourceType;
}

export interface ImportResult {
  rows_in_file: number;
  /** New records stored. */
  rows_ingested: number;
  /** Already stored for the same case. */
  duplicates_ignored: number;
  /** Identical rows within the file: one copy is kept. */
  repeats_in_file: number;
  located: LocationCounts;
  warnings: string[];
}

export interface ImportJob extends ImportChoice {
  job_id: string;
  case_id: string;
  filename: string;
  size_bytes: number;
  state: ImportState;
  /** NEEDS_CONFIRM: what the file looks like, where that differs from the choice. */
  detected: Partial<ImportChoice> | null;
  rows_read: number;
  percent: number;
  result: ImportResult | null;
  error: string | null;
  /** The uploaded file is still on the server, so a failed import can be tried again. */
  has_file: boolean;
  created_at: string;
  updated_at: string;
}

/** IPDR records stored by an older version, which block new IPDR uploads. */
export interface LegacyRecords {
  records: number;
  files: { filename: string; records: number; expires: string }[];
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

// ---- IPDR calling-app analysis (IPDR Apps tab) ----

/** CALL: call traffic (set-up, relay or media). MESSAGING: the app was in use, not necessarily a call. */
export type AppCategory = 'CALL' | 'MESSAGING';
/** HIGH: app-owned IPs and call ports. MEDIUM: strong pattern. LOW: looks like VoIP, app unknown. */
export type Confidence = 'HIGH' | 'MEDIUM' | 'LOW';

export interface IpdrAppRow {
  app: string;
  category: AppCategory;
  records: number;
  numbers: number;
  first_seen: string;
  last_seen: string;
  source_types: SourceType[];
  /** Records per confidence level. */
  confidence: Partial<Record<Confidence, number>>;
}

/** One number's use of one app. */
export interface IpdrNumberAppRow {
  msisdn: string;
  app: string;
  category: AppCategory;
  records: number;
  /** Distinct servers / peers contacted. */
  destinations: number;
  first_seen: string;
  last_seen: string;
  imeis: string[];
  source_type: SourceType;
}

export interface IpdrAnalysisSummary {
  status: string;
  case_id: string;
  analysed: boolean;
  analysed_at: string | null;
  /** IPDR records were uploaded after the analysis ran: run it again to include them. */
  stale: boolean;
  totals: {
    ipdr_records: number;
    app_records: number;
    call_records: number;
    messaging_records: number;
    numbers_with_calls: number;
    numbers_with_apps: number;
  };
  /** Calls first, then messaging; most records first. */
  apps: IpdrAppRow[];
  /** At most 1000. */
  numbers: IpdrNumberAppRow[];
  numbers_truncated: boolean;
}

export interface IpdrEventFilter {
  app?: string;
  category?: AppCategory;
  msisdn?: string;
}

/** A rule used to recognise an app, in the order they are tried. */
export interface VoipSignature {
  id: string;
  app: string;
  category: AppCategory;
  confidence: Confidence;
  networks: string[];
  ports: string[];
  evidence: string;
  /** >0: counts only when the number reached this many of the rule's addresses within 10 minutes. */
  min_distinct: number;
}

// ---- Who owns a destination IP (offline IP owner database) ----

export interface IpOwnerStatus {
  loaded: boolean;
  /** The file is in ip_data/ (it may still be loading). */
  installed: boolean;
  file: string | null;
  prefixes: number;
  loaded_at: string | null;
}

export interface IpOwner {
  ip: string;
  /** '' when the address is not in the database. */
  owner: string;
  /** Mobile operator, ISP, Cloud / hosting, CDN, App / service company, Phone maker, Private network, or ''. */
  kind: string;
  asn: number;
  country: string;
}

export interface DestinationOwner {
  owner: string;
  owner_type: string;
  asns: number[];
  country: string;
  records: number;
  numbers: number;
  addresses: number;
  top_addresses: string[];
  top_ports: number[];
}

export interface DestinationOwners {
  status: string;
  case_id: string;
  database: IpOwnerStatus;
  /** Most records first. */
  owners: DestinationOwner[];
}

// ---- Searches: area, numbers and IMEIs, IP addresses ----

/** Filters shared by the searches. Empty lists mean no filter. */
export interface SearchFilter {
  time_from: string;
  time_to: string;
  record_types: FileCategory[];
  source_types: SourceType[];
  operators: string[];
  apps: string[];
  category: AppCategory | null;
  dest_ports: number[];
  hide_service_numbers: boolean;
}

export interface AnalysisState {
  ipdr_records: number;
  analysed: boolean;
  stale: boolean;
}

export interface FilterOptions {
  operators: string[];
  apps: string[];
  analysis: AnalysisState;
}

export interface AreaCentre {
  lat: number;
  lon: number;
  label: string;
}

export interface AreaQuery extends SearchFilter {
  case_id: string;
  lat: number;
  lon: number;
  radius_m: number;
  buffer_m: number;
}

export type AreaRing = 'INSIDE' | 'BUFFER';

export interface AreaTower {
  cell: string;
  operator: string;
  circle: string | null;
  town: string | null;
  site_name: string | null;
  address: string | null;
  lat: number;
  lon: number;
  azimuth: number | null;
  status: string | null;
  out_of_service: boolean;
  distance: number;
  ring: AreaRing;
  in_master: boolean;
  records: number;
  numbers: number;
}

export interface AppConnection {
  time: string;
  public_ip: string;
  public_port: number;
  dest_ip: string;
  dest_port: number;
}

export interface AreaNumber {
  phone: string;
  records: number;
  cells: number;
  first_seen: string;
  last_seen: string;
  nearest_m: number;
  ring: AreaRing;
  imeis: string[];
  operators: string[];
  sources: SourceType[];
  record_types: FileCategory[];
  apps: {
    app: string;
    category: AppCategory;
    records: number;
    first_seen: string;
    last_seen: string;
    confidence: Confidence;
    /** The latest 5 with a public address. */
    connections: AppConnection[];
  }[];
}

export interface AreaNumbers {
  numbers: AreaNumber[];
  total_numbers: number;
  unlocated_records: number;
  unlocated_numbers: number;
  hidden_service_numbers: number;
  analysis: AnalysisState;
}

export interface SharedGroup {
  value: string;
  members: number;
  records: number;
  first_seen: string;
  last_seen: string;
  list: {
    value: string;
    records: number;
    first_seen: string;
    last_seen: string;
    operators: string[];
    record_types: string[];
    source_types: string[];
  }[];
}

interface Counted {
  records: number;
  first_seen: string;
  last_seen: string;
}

/** Counts of one of the numbers or IMEIs asked for. */
type OfTarget = Counted & { target: string };

export interface IdentityProfile {
  targets: { kind: 'NUMBER' | 'IMEI'; value: string }[];
  by_type: (OfTarget & { record_type: FileCategory; source_type: SourceType })[];
  linked: (OfTarget & { value: string })[];
  cells: (OfTarget & { cell: string; lat: number | null; lon: number | null })[];
  apps: (OfTarget & { app: string; category: AppCategory })[];
  /** The records of all of them together. */
  events: AgentQueryResult;
}

// ---- Cases ----

export interface CaseInfo {
  case_id: string;
  title: string | null;
  records: Partial<Record<FileCategory, number>>;
  last_used: string | null;
}

/** A number whose own records were requested ("Suspect Mobile" files). */
export interface Suspect {
  number: string;
  records: Partial<Record<FileCategory, number>>;
  first_seen: string;
  last_seen: string;
}

export interface CommonPlaces {
  numbers: string[];
  window_minutes: number;
  meetings: {
    number_a: string;
    number_b: string;
    cell: string;
    day: string;
    times: number;
    first_time: string;
    last_time: string;
    closest_seconds: number;
    address: string | null;
  }[];
  places: (Counted & { cell: string; shared_by: number; numbers: string[]; address: string | null })[];
}

export interface TowerMatrix {
  min_towers: number;
  towers_searched: number;
  matched_count: number;
  data: (Counted & { msisdn: string; towers_matched: number; towers: string[] })[];
}

export interface IpResolution {
  ip: string;
  port: number | null;
  time: string;
  kind: string;
  explanation: string;
  /** The address identifies exactly one number. */
  certain: boolean;
  note: string | null;
  matches: {
    number: string;
    records: number;
    imeis: string[];
    operators: string[];
    ports: number[];
    session_from: string;
    session_to: string;
    seconds_away: number;
    cells: string[];
    files: string[];
  }[];
}

export interface Counterparts {
  matched: {
    number: string;
    other: string;
    apps: string[];
    connections: number;
    first_seen: string;
    last_seen: string;
    addresses: string[];
  }[];
  requests: {
    ip: string;
    port: number;
    owner: string;
    time_from: string;
    time_to: string;
    connections: number;
    numbers: string[];
    apps: string[];
  }[];
  requests_truncated: boolean;
}

export interface RelayEvidence {
  numbers: {
    msisdn: string;
    connections: number;
    first_seen: string;
    last_seen: string;
    addresses: string[];
    nearby_apps: { app: string; connections: number }[];
  }[];
}

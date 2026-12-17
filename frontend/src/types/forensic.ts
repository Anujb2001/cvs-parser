export type OperatorType = 'AIRTEL' | 'JIO' | 'VI';
export type FileCategory = 'CDR' | 'IPDR' | 'IPDUMP';

export interface UploadFileResult {
  filename: string;
  status: 'SUCCESS' | 'FAILED';
  rows_ingested?: number;
  error?: string;
}

export interface UploadResponse {
  status: 'SUCCESS' | 'PARTIAL';
  case_id: string;
  filename: string;
  rows_ingested: number;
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
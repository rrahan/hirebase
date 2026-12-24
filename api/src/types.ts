export interface Env {
  TURSO_DATABASE_URL: string;
  TURSO_AUTH_TOKEN: string;
  ALLOWED_ORIGIN?: string;
  SITE_URL?: string;
}

export interface JobCardDto {
  id: string;
  board_id: string;
  company_id: string;
  company_slug: string;
  company_name: string;
  ats_type: string;
  title: string;
  locations_text: string | null;
  additional_locs: string[];
  country_code: string | null;
  remote_type: string;
  time_type: string | null;
  tags: string[];
  external_req_id: string | null;
  dedup_key: string | null;
  also_listed_count: number;
  redirect_url: string;
  posted_label: string | null;
  posted_approx_at: string | null;
  sort_at: string;
  first_seen_at: string;
  is_bootstrap: boolean;
}

export interface CompanyDto {
  id: string;
  name: string;
  slug: string;
  domain: string | null;
  logo_url: string | null;
  open_job_count: number;
}

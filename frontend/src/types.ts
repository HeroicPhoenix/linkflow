export interface Link {
  id: number;
  code: string;
  title: string;
  note: string;
  target_url: string;
  short_url: string;
  enabled: boolean;
  redirect_type: number;
  starts_at: string | null;
  expires_at: string | null;
  max_visits: number | null;
  visit_count: number;
  status: string;
  bound_qr_count: number;
  created_at: string;
  updated_at: string;
  default_qr_id?: number;
  qrcodes?: QR[];
}
export interface QR {
  id: number;
  code: string;
  kind: "dynamic" | "static";
  title: string;
  note: string;
  content: string | null;
  content_type: string;
  link_id: number | null;
  link_title: string | null;
  link_status: string | null;
  public_url: string | null;
  enabled: boolean;
  foreground: string;
  background: string;
  logo_id: string | null;
  created_at: string;
  updated_at: string;
}
export interface Stats {
  pv: number;
  uv: number;
  link_count: number;
  qr_count: number;
  total: number;
  trend: { day: string; pv: number; uv: number }[];
  sources: Distribution[];
  browsers: Distribution[];
  systems: Distribution[];
  devices: Distribution[];
  events: {
    id: number;
    link_id: number;
    qr_id: number | null;
    visited_at: string;
    source: string;
    browser: string;
    os: string;
    device: string;
  }[];
}
export interface Distribution {
  name: string;
  count: number;
}
export interface RegistrationConfig {
  visible: boolean;
  text: string;
  url: string;
}
export interface PublicSiteConfig {
  icp: RegistrationConfig;
  psb: RegistrationConfig;
}

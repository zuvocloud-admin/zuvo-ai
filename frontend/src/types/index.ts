export interface TenantInfo {
  tenant_id: string;
  business_name: string;
  city: string;
  connected_lines_count: number;
  whatsapp_lines: WhatsAppLineInfo[];
}

export interface WhatsAppLineInfo {
  number_id: string;
  meta_phone_number_id: string;
  waba_id?: string | null;
  display_phone_number: string;
  assigned_worker: string;
  worker_id: string | null;
  status: string;
  has_custom_token?: boolean;
}

export interface WorkerSummary {
  worker_id: string;
  worker_name: string;
  designation: string;
  phone_number: string;
  meta_phone_number_id: string;
  total_messages_today: number;
  active_conversations_count: number;
}

export interface DashboardMessageItem {
  id: string;
  conversation_id?: string;
  whatsapp_number_id?: string;
  assigned_worker_id?: string | null;
  assigned_worker_name?: string | null;
  wamid: string;
  direction: 'INBOUND' | 'OUTBOUND';
  sender_phone: string;
  recipient_phone: string;
  message_type: string;
  content: string;
  parsed_intent: string | null;
  confidence_score: number | null;
  worker_id: string | null;
  worker_name: string;
  worker_phone: string | null;
  customer_id: string | null;
  customer_name: string;
  customer_phone: string;
  created_at: string;
  ai_status?: 'PENDING' | 'AI_PENDING' | 'EXTRACTED' | 'NEEDS_REVIEW' | 'SKIPPED' | string;
  status?: string;
  extraction?: Record<string, unknown> | null;
}

export interface DashboardMetrics {
  tenant_id: string;
  business_name: string;
  total_messages_today: number;
  total_inbound: number;
  total_outbound: number;
  active_workers_count: number;
  active_customers_count: number;
  pending_approvals_count: number;
}

export interface ConversationHandoverItem {
  id: string;
  conversation_id: string;
  lead_id: string | null;
  from_worker_id: string | null;
  from_worker_name: string;
  to_worker_id: string;
  to_worker_name: string;
  note: string;
  wa_notified: boolean;
  read_at: string | null;
  created_at: string | null;
}

export interface HandoverNotificationItem extends ConversationHandoverItem {
  customer_id: string;
  customer_name: string;
  customer_phone: string;
}

export interface HandoverNotificationsResponse {
  unread: number;
  items: HandoverNotificationItem[];
}

export interface AssignableWorker {
  id: string;
  name: string;
  role: 'OWNER' | 'MANAGER' | 'SALES_WORKER' | string;
  whatsapp_phone: string | null;
}

export interface AssignConversationResponse {
  status: string;
  handover_id: string;
  conversation_id: string;
  lead_id: string | null;
  assigned_worker_id: string;
  assigned_worker_name: string;
  note: string;
  wa_status: string;
}

export interface DashboardFeedResponse {
  metrics: DashboardMetrics;
  workers: WorkerSummary[];
  messages: DashboardMessageItem[];
  handovers?: ConversationHandoverItem[];
  filter_applied: {
    worker_id: string | null;
    customer_id: string | null;
    customer_phone: string | null;
    limit: number;
    offset: number;
  };
}

export interface CustomerRecord {
  id: string;
  company_name: string;
  contact_person: string | null;
  primary_phone: string;
  credit_limit: number;
  current_outstanding: number;
  is_blocked: boolean;
  created_at: string | null;
}

export interface HealthStatus {
  status: string;
  app_name: string;
  version: string;
  environment: string;
  components: {
    database: string;
    redis_cache: string;
    meta_cloud_api: string;
    sse_clients?: number;
  };
}

export interface RegisterBusinessPayload {
  business_name: string;
  city?: string;
  owner_name: string;
  phone_number: string;
  email?: string;
  password: string;
}

export interface TeamMemberInfo {
  user_id: string;
  worker_id: string;
  full_name: string;
  email: string | null;
  phone_number: string | null;
  role: 'OWNER' | 'MANAGER' | 'SALES_WORKER';
  is_active: boolean;
  assigned_lines_count: number;
  last_login_at: string | null;
}

export interface ManagedWhatsAppLine extends WhatsAppLineInfo {
  label?: string | null;
  purpose?: string | null;
  is_placeholder?: boolean;
}

export interface TeamOverviewResponse {
  members: TeamMemberInfo[];
  whatsapp_lines: ManagedWhatsAppLine[];
}

export * from './phase1';

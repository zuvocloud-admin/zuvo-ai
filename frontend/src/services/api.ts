import {
  AuthUser,
  CustomerRecord,
  DashboardFeedResponse,
  HealthStatus,
  LoginResponse,
  ManagedWhatsAppLine,
  RegisterBusinessPayload,
  TeamOverviewResponse,
  TenantInfo,
} from '../types';

const API_BASE = '/api/v1';
const TOKEN_STORAGE_KEY = 'zuvo_auth_token';

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(fn: (() => void) | null): void {
  unauthorizedHandler = fn;
}

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

async function authFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const token = getStoredToken();
  const headers = new Headers(init.headers || {});
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  const res = await fetch(input, { ...init, headers });
  if (res.status === 401 && unauthorizedHandler) {
    unauthorizedHandler();
  }
  return res;
}

export async function loginUser(identifier: string, password: string): Promise<LoginResponse> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ identifier, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Invalid email/phone or password');
  }
  return res.json();
}

export async function registerBusiness(payload: RegisterBusinessPayload): Promise<LoginResponse> {
  const res = await fetch(`${API_BASE}/auth/register-business`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Could not register business. Please check your details.');
  }
  return res.json();
}

export async function fetchTeamOverview(): Promise<TeamOverviewResponse> {
  const res = await authFetch(`${API_BASE}/team/overview`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to load team and WhatsApp lines');
  }
  return res.json();
}

export async function createTeamMember(payload: {
  full_name: string;
  phone_number: string;
  email?: string;
  password: string;
  role: 'WORKER' | 'MANAGER';
  designation?: string;
  create_placeholder_line: boolean;
}): Promise<{ status: string }> {
  const res = await authFetch(`${API_BASE}/team/members`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to add team member');
  }
  return res.json();
}

export async function updateTeamMember(
  memberId: string,
  payload: {
    full_name?: string;
    designation?: string;
    is_active?: boolean;
    new_password?: string;
  }
): Promise<{ status: string }> {
  const res = await authFetch(`${API_BASE}/team/members/${memberId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to update team member');
  }
  return res.json();
}

export async function createWhatsAppLine(payload: {
  display_phone_number: string;
  meta_phone_number_id?: string;
  waba_id?: string;
  display_name?: string;
  assigned_user_id?: string;
  access_token?: string;
}): Promise<{ status: string; whatsapp_line: ManagedWhatsAppLine }> {
  const res = await authFetch(`${API_BASE}/team/whatsapp-numbers`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to connect WhatsApp number');
  }
  return res.json();
}

export async function updateWhatsAppLine(
  numberId: string,
  payload: {
    display_phone_number?: string;
    meta_phone_number_id?: string;
    waba_id?: string;
    display_name?: string;
    assigned_user_id?: string;
    status?: 'ACTIVE' | 'PAUSED' | 'REVOKED';
    access_token?: string;
    clear_custom_token?: boolean;
  }
): Promise<{ status: string; whatsapp_line: ManagedWhatsAppLine }> {
  const res = await authFetch(`${API_BASE}/team/whatsapp-numbers/${numberId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to update WhatsApp line');
  }
  return res.json();
}

export async function fetchMe(): Promise<AuthUser> {
  const res = await authFetch(`${API_BASE}/auth/me`);
  if (!res.ok) {
    throw new Error('Session invalid or expired');
  }
  return res.json();
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch(`${API_BASE}/health`);
  if (!res.ok) throw new Error(`Health check failed: ${res.statusText}`);
  return res.json();
}

export async function fetchTenants(): Promise<TenantInfo[]> {
  const res = await authFetch(`${API_BASE}/dashboard/tenants`);
  if (!res.ok) throw new Error(`Failed to fetch tenants: ${res.statusText}`);
  return res.json();
}

export async function fetchCustomers(tenantId: string): Promise<CustomerRecord[]> {
  const res = await authFetch(`${API_BASE}/dashboard/customers?tenant_id=${tenantId}`);
  if (!res.ok) throw new Error(`Failed to fetch customers: ${res.statusText}`);
  return res.json();
}

export async function fetchDashboardFeed(params: {
  tenantId: string;
  workerId?: string | null;
  customerId?: string | null;
  customerPhone?: string | null;
  limit?: number;
  offset?: number;
}): Promise<DashboardFeedResponse> {
  const searchParams = new URLSearchParams();
  searchParams.append('tenant_id', params.tenantId);
  if (params.workerId) searchParams.append('worker_id', params.workerId);
  if (params.customerId) searchParams.append('customer_id', params.customerId);
  if (params.customerPhone) searchParams.append('customer_phone', params.customerPhone);
  if (params.limit) searchParams.append('limit', params.limit.toString());
  if (params.offset) searchParams.append('offset', params.offset.toString());

  const res = await authFetch(`${API_BASE}/dashboard/feed?${searchParams.toString()}`);
  if (!res.ok) throw new Error(`Failed to fetch feed: ${res.statusText}`);
  return res.json();
}

export async function sendOutboundMessage(payload: {
  recipient_phone: string;
  message_text: string;
  sender_number_id?: string;
}): Promise<{ status: string; wamid?: string }> {
  const res = await authFetch(`${API_BASE}/messages/send`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    let msg = errorData.detail || `Failed to send message: ${res.statusText}`;
    if (typeof msg === 'object') msg = JSON.stringify(msg);
    if (msg.includes('Recipient phone number not in allowed list')) {
      msg = `Meta Cloud API Error: Recipient ${payload.recipient_phone} is not in your Meta Tester allowed list. Add it in Meta API Setup or test with your verified number.`;
    }
    throw new Error(msg);
  }
  return res.json();
}

export async function simulateInboundMessage(payload: {
  phone_number_id: string;
  sender_phone: string;
  sender_name: string;
  message_text: string;
}): Promise<{ status: string; wamid?: string }> {
  const res = await authFetch(`${API_BASE}/messages/simulate-inbound`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    let msg = errorData.detail || `Failed to simulate message: ${res.statusText}`;
    if (typeof msg === 'object') msg = JSON.stringify(msg);
    throw new Error(msg);
  }
  return res.json();
}

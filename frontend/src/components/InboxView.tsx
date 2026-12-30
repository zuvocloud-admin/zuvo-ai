import React, { useState, useEffect, useCallback } from 'react';
import { Bell, CheckCircle2, RefreshCw, Send, UserPlus, X } from 'lucide-react';
import {
  fetchTenants,
  fetchCustomers,
  fetchDashboardFeed,
  fetchAssignableWorkers,
  assignConversation,
  fetchNotifications,
  markNotificationRead,
  sendOutboundMessage,
  simulateInboundMessage,
} from '../services/api';
import {
  AssignableWorker,
  CustomerRecord,
  DashboardFeedResponse,
  HandoverNotificationItem,
  TenantInfo,
} from '../types';
import { MetricsCards } from './MetricsCards';
import { GateG6FilterBar } from './GateG6FilterBar';
import { ConversationsList } from './ConversationsList';
import { ChatTimeline } from './ChatTimeline';
import { ReplyComposer } from './ReplyComposer';
import { Customer360Drawer } from './Customer360Drawer';
import { SimulationModal } from './SimulationModal';

interface InboxViewProps {
  messageTick: number;
  leadTick?: number;
  canManage?: boolean;
  onNotificationsChange?: (unread: number) => void;
}

/** The original WhatsApp inbox (feed + filters + composer + conversation handovers). */
export const InboxView: React.FC<InboxViewProps> = ({
  messageTick,
  leadTick = 0,
  canManage = false,
  onNotificationsChange,
}) => {
  const [tenants, setTenants] = useState<TenantInfo[]>([]);
  const [selectedTenantId, setSelectedTenantId] = useState<string>('');
  const [customers, setCustomers] = useState<CustomerRecord[]>([]);
  const [feedData, setFeedData] = useState<DashboardFeedResponse | null>(null);

  // Gate G6 Filter State
  const [selectedWorkerId, setSelectedWorkerId] = useState<string | null>(null);
  const [selectedCustomerId, setSelectedCustomerId] = useState<string | null>(null);
  const [searchPhone, setSearchPhone] = useState<string>('');

  // Active Thread / Customer Selection in UI
  const [activeCustomerPhone, setActiveCustomerPhone] = useState<string | null>(null);

  const [autoRefresh, setAutoRefresh] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [isSimulationOpen, setIsSimulationOpen] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  // Handover / assignment state
  const [assignableWorkers, setAssignableWorkers] = useState<AssignableWorker[]>([]);
  const [notifications, setNotifications] = useState<HandoverNotificationItem[]>([]);
  const [isAssignOpen, setIsAssignOpen] = useState<boolean>(false);
  const [assignWorkerId, setAssignWorkerId] = useState<string>('');
  const [assignNote, setAssignNote] = useState<string>('Please handle this customer.');
  const [assignNotifyWa, setAssignNotifyWa] = useState<boolean>(true);
  const [isAssigning, setIsAssigning] = useState<boolean>(false);
  const [assignError, setAssignError] = useState<string | null>(null);

  useEffect(() => {
    fetchTenants()
      .then((list) => {
        setTenants(list);
        if (list.length > 0) setSelectedTenantId(list[0].tenant_id);
      })
      .catch((err: any) => setError(err.message || 'Failed to initialize ZuvoCloud platform.'));
  }, []);

  useEffect(() => {
    if (!selectedTenantId) return;
    fetchCustomers(selectedTenantId)
      .then(setCustomers)
      .catch((err) => console.error('Failed to load customers:', err));
  }, [selectedTenantId]);

  const loadFeed = useCallback(async (showSpinner = false) => {
    if (!selectedTenantId) return;
    if (showSpinner) setIsRefreshing(true);

    try {
      const data = await fetchDashboardFeed({
        tenantId: selectedTenantId,
        workerId: selectedWorkerId,
        customerId: selectedCustomerId,
        customerPhone: searchPhone || undefined,
        limit: 100,
      });
      setFeedData(data);
      setError(null);

      if (!activeCustomerPhone && data.messages.length > 0) {
        const firstPhone = data.messages[0].customer_phone || data.messages[0].sender_phone;
        setActiveCustomerPhone(firstPhone);
      }
    } catch (err: any) {
      console.error('Feed fetch error:', err);
    } finally {
      if (showSpinner) setIsRefreshing(false);
    }
  }, [selectedTenantId, selectedWorkerId, selectedCustomerId, searchPhone, activeCustomerPhone]);

  useEffect(() => {
    loadFeed(true);
  }, [loadFeed]);

  const refreshNotifications = useCallback(() => {
    fetchNotifications(true)
      .then((res) => {
        setNotifications(res.items);
        onNotificationsChange?.(res.unread);
      })
      .catch(() => undefined);
  }, [onNotificationsChange]);

  useEffect(() => {
    refreshNotifications();
    if (canManage) {
      fetchAssignableWorkers()
        .then(setAssignableWorkers)
        .catch(() => undefined);
    }
  }, [canManage, refreshNotifications]);

  // Live updates: SSE message/lead events trigger a debounced refetch; slow poll as a safety net
  useEffect(() => {
    if (!autoRefresh || (messageTick === 0 && leadTick === 0)) return;
    const timer = setTimeout(() => {
      loadFeed(false);
      refreshNotifications();
    }, 250);
    return () => clearTimeout(timer);
  }, [messageTick, leadTick]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!autoRefresh) return;
    const interval = setInterval(() => loadFeed(false), 30000);
    return () => clearInterval(interval);
  }, [autoRefresh, loadFeed]);

  useEffect(() => {
    if (!selectedTenantId || !feedData) return;
    fetchCustomers(selectedTenantId).then(setCustomers).catch(() => undefined);
  }, [feedData?.metrics.total_messages_today]);

  const handleSelectCustomerFilter = (customerId: string | null) => {
    setSelectedCustomerId(customerId);
    if (customerId) {
      const cust = customers.find((c) => c.id === customerId);
      if (cust) setActiveCustomerPhone(cust.primary_phone);
    }
  };

  const handleResetFilters = () => {
    setSelectedWorkerId(null);
    setSelectedCustomerId(null);
    setSearchPhone('');
  };

  const handleSendOutbound = async (payload: { recipient_phone: string; message_text: string; sender_number_id?: string }) => {
    await sendOutboundMessage(payload);
    await loadFeed(false);
  };

  const handleSimulate = async (payload: { phone_number_id: string; sender_phone: string; sender_name: string; message_text: string }) => {
    await simulateInboundMessage(payload);
    await loadFeed(false);
  };

  const currentCustomer = customers.find(
    (c) => c.primary_phone === activeCustomerPhone || c.id === selectedCustomerId
  ) || null;

  const currentTenant = tenants.find((t) => t.tenant_id === selectedTenantId);
  const activeLines = currentTenant?.whatsapp_lines || [];

  const activeThreadMessages = activeCustomerPhone && feedData
    ? feedData.messages.filter(
        (m) => (m.customer_phone || (m.direction === 'INBOUND' ? m.sender_phone : m.recipient_phone)) === activeCustomerPhone
      )
    : [];
  const activeConvId = activeThreadMessages[0]?.conversation_id || null;
  const activeAssignedWorkerId = activeThreadMessages[0]?.assigned_worker_id || null;
  const activeAssignedWorkerName = activeThreadMessages[0]?.assigned_worker_name || null;

  const openAssignModal = () => {
    setAssignError(null);
    const defaultTarget = assignableWorkers.find((w) => w.id !== activeAssignedWorkerId) || assignableWorkers[0];
    setAssignWorkerId(defaultTarget?.id || '');
    setAssignNote('Please handle this customer.');
    setAssignNotifyWa(Boolean(defaultTarget?.whatsapp_phone));
    setIsAssignOpen(true);
  };

  const handleAssignSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeConvId || !assignWorkerId) return;
    try {
      setIsAssigning(true);
      setAssignError(null);
      const res = await assignConversation(activeConvId, {
        worker_id: assignWorkerId,
        note: assignNote.trim() || 'Please handle this customer.',
        notify_whatsapp: assignNotifyWa,
      });
      setIsAssignOpen(false);
      const waMsg =
        res.wa_status === 'queued'
          ? ' + WhatsApp alert queued'
          : res.wa_status === 'skipped_no_phone'
          ? ' (in-app only: no phone set)'
          : '';
      setToast(`Assigned to ${res.assigned_worker_name}${waMsg}`);
      setTimeout(() => setToast(null), 4000);
      await loadFeed(false);
      refreshNotifications();
    } catch (err: any) {
      setAssignError(err.message || 'Failed to assign conversation.');
    } finally {
      setIsAssigning(false);
    }
  };

  const handleOpenNotification = async (n: HandoverNotificationItem) => {
    setActiveCustomerPhone(n.customer_phone);
    setSelectedCustomerId(n.customer_id);
    try {
      await markNotificationRead(n.id);
    } catch {
      // non-blocking
    }
    refreshNotifications();
  };

  const selectedAssignWorker = assignableWorkers.find((w) => w.id === assignWorkerId);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-slate-500">
          WhatsApp activity across all staff lines{currentTenant?.city ? ` · ${currentTenant.city}` : ''}
        </p>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setAutoRefresh(!autoRefresh)}
            aria-pressed={autoRefresh}
            title="Toggle live updates"
            className={`inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-sm font-medium transition ${
              autoRefresh
                ? 'border-brand-200 bg-brand-50 text-brand-700 hover:bg-brand-100'
                : 'border-slate-300 bg-white text-slate-600 hover:bg-slate-50'
            }`}
          >
            <span className="relative flex h-2 w-2">
              {autoRefresh && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-brand-400 opacity-60" />}
              <span className={`relative inline-flex h-2 w-2 rounded-full ${autoRefresh ? 'bg-brand-600' : 'bg-slate-400'}`} />
            </span>
            {autoRefresh ? 'Live' : 'Paused'}
          </button>
          <button onClick={() => loadFeed(true)} disabled={isRefreshing} className="btn-icon" title="Refresh now" aria-label="Refresh">
            <RefreshCw className={`h-4 w-4 ${isRefreshing ? 'animate-spin text-brand-600' : ''}`} />
          </button>
          <button onClick={() => setIsSimulationOpen(true)} className="btn-primary">
            <Send className="h-4 w-4" />
            <span className="hidden sm:inline">Simulate message</span>
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
          <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />
          {error}
        </div>
      )}

      {toast && (
        <div role="status" className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          {toast}
        </div>
      )}

      {notifications.length > 0 && (
        <div className="space-y-2">
          {notifications.slice(0, 3).map((n) => (
            <div
              key={n.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-4 py-2.5 text-sm text-amber-900"
            >
              <div className="flex min-w-0 items-start gap-2">
                <Bell className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                <p className="min-w-0">
                  <span className="font-semibold">New handover from {n.from_worker_name}:</span>{' '}
                  <span className="font-medium">{n.customer_name}</span>{' '}
                  <span className="font-mono text-xs text-amber-700">(+{n.customer_phone})</span>
                  {n.note && <span className="text-amber-800"> — “{n.note}”</span>}
                </p>
              </div>
              <button
                type="button"
                onClick={() => handleOpenNotification(n)}
                className="shrink-0 rounded-md border border-amber-300 bg-white px-2.5 py-1 text-xs font-medium text-amber-800 hover:bg-amber-100"
              >
                Open & mark read
              </button>
            </div>
          ))}
        </div>
      )}

      <MetricsCards metrics={feedData?.metrics || null} customers={customers} />

      <GateG6FilterBar
        workers={feedData?.workers || []}
        customers={customers}
        selectedWorkerId={selectedWorkerId}
        onSelectWorker={setSelectedWorkerId}
        selectedCustomerId={selectedCustomerId}
        onSelectCustomer={handleSelectCustomerFilter}
        searchPhone={searchPhone}
        onSearchPhoneChange={setSearchPhone}
        onResetFilters={handleResetFilters}
      />

      <div className="grid grid-cols-1 gap-4 lg:h-[calc(100vh-8rem)] lg:min-h-[600px] lg:max-h-[860px] lg:grid-cols-12">
        <div className="h-[420px] lg:col-span-3 lg:h-auto lg:min-h-0">
          <ConversationsList
            messages={feedData?.messages || []}
            selectedCustomerPhone={activeCustomerPhone}
            onSelectCustomerPhone={(phone) => {
              setActiveCustomerPhone(phone);
              const matched = customers.find((c) => c.primary_phone === phone);
              if (matched) setSelectedCustomerId(matched.id);
            }}
          />
        </div>

        <section className="card flex h-[640px] flex-col overflow-hidden lg:col-span-6 lg:h-auto lg:min-h-0">
          <ChatTimeline
            messages={feedData?.messages || []}
            selectedCustomerPhone={activeCustomerPhone}
            handovers={feedData?.handovers || []}
            assignedWorkerName={activeAssignedWorkerName}
            canManage={canManage}
            onOpenAssign={openAssignModal}
          />
          <ReplyComposer
            lines={activeLines}
            recipientPhone={activeCustomerPhone || ''}
            preferredNumberId={(() => {
              if (!activeCustomerPhone || !feedData) return undefined;
              const lastInbound = feedData.messages.find(
                (m) => m.direction === 'INBOUND' && (m.customer_phone === activeCustomerPhone || m.sender_phone === activeCustomerPhone)
              );
              const refMsg = lastInbound || activeThreadMessages[0];
              if (!refMsg) return undefined;
              const matched = activeLines.find(
                (l) =>
                  (refMsg.whatsapp_number_id && l.number_id === refMsg.whatsapp_number_id) ||
                  (refMsg.worker_phone && l.display_phone_number === refMsg.worker_phone) ||
                  (refMsg.worker_id && l.worker_id === refMsg.worker_id)
              );
              return matched?.number_id;
            })()}
            onSendMessage={handleSendOutbound}
          />
        </section>

        <div className="lg:col-span-3 lg:min-h-0">
          <Customer360Drawer customer={currentCustomer} messages={feedData?.messages || []} />
        </div>
      </div>

      {isAssignOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-sm">
          <form
            onSubmit={handleAssignSubmit}
            className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-xl"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <UserPlus className="h-5 w-5 text-brand-600" />
                <h3 className="text-base font-semibold text-slate-900">Assign conversation</h3>
              </div>
              <button
                type="button"
                onClick={() => setIsAssignOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                aria-label="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mt-1 text-sm text-slate-500">
              Hand over <span className="font-medium text-slate-800">{currentCustomer?.company_name || activeCustomerPhone}</span> to a salesperson with an internal note.
            </p>

            <div className="mt-4 space-y-4">
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-700">Assign to</span>
                <select
                  value={assignWorkerId}
                  onChange={(e) => {
                    const nextId = e.target.value;
                    setAssignWorkerId(nextId);
                    const w = assignableWorkers.find((x) => x.id === nextId);
                    setAssignNotifyWa(Boolean(w?.whatsapp_phone));
                  }}
                  required
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 focus:border-brand-500 focus:outline-none focus:ring-4 focus:ring-brand-500/10"
                >
                  {assignableWorkers.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name} ({w.role.replace('_', ' ').toLowerCase()})
                      {w.whatsapp_phone ? ` · +${w.whatsapp_phone}` : ''}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-700">Internal note (not sent to customer)</span>
                <textarea
                  rows={3}
                  value={assignNote}
                  onChange={(e) => setAssignNote(e.target.value)}
                  placeholder="Please handle this customer."
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-800 focus:border-brand-500 focus:outline-none focus:ring-4 focus:ring-brand-500/10"
                />
              </label>

              <label className="flex items-start gap-2.5 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={assignNotifyWa && Boolean(selectedAssignWorker?.whatsapp_phone)}
                  disabled={!selectedAssignWorker?.whatsapp_phone}
                  onChange={(e) => setAssignNotifyWa(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                />
                <span>
                  Also send WhatsApp alert
                  {selectedAssignWorker?.whatsapp_phone ? (
                    <span className="block text-xs text-slate-500">
                      To <span className="font-mono">+{selectedAssignWorker.whatsapp_phone}</span> (requires 24h window or approved template on Meta).
                    </span>
                  ) : (
                    <span className="block text-xs text-slate-400">No phone number saved for this team member.</span>
                  )}
                </span>
              </label>

              {assignError && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {assignError}
                </div>
              )}
            </div>

            <div className="mt-6 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setIsAssignOpen(false)}
                className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button type="submit" disabled={isAssigning || !assignWorkerId} className="btn-primary px-4 py-2">
                <UserPlus className="h-4 w-4" />
                {isAssigning ? 'Assigning…' : 'Assign & Notify'}
              </button>
            </div>
          </form>
        </div>
      )}

      <SimulationModal
        isOpen={isSimulationOpen}
        onClose={() => setIsSimulationOpen(false)}
        lines={activeLines}
        onSimulate={handleSimulate}
      />
    </div>
  );
};

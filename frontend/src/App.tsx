import React, { useState, useEffect, useCallback } from 'react';
import { PhoneCall, ShieldCheck } from 'lucide-react';
import {
  fetchHealth,
  fetchTenants,
  fetchCustomers,
  fetchDashboardFeed,
  fetchMe,
  getStoredToken,
  setStoredToken,
  setUnauthorizedHandler,
  sendOutboundMessage,
  simulateInboundMessage,
} from './services/api';
import {
  AuthUser,
  TenantInfo,
  HealthStatus,
  DashboardFeedResponse,
  CustomerRecord,
} from './types';
import { LoginPage } from './components/LoginPage';
import { Header } from './components/Header';
import { MetricsCards } from './components/MetricsCards';
import { GateG6FilterBar } from './components/GateG6FilterBar';
import { ConversationsList } from './components/ConversationsList';
import { ChatTimeline } from './components/ChatTimeline';
import { ReplyComposer } from './components/ReplyComposer';
import { Customer360Drawer } from './components/Customer360Drawer';
import { SimulationModal } from './components/SimulationModal';
import { TeamManagementModal } from './components/TeamManagementModal';

export const App: React.FC = () => {
  // Authentication State
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isCheckingAuth, setIsCheckingAuth] = useState<boolean>(true);

  // Global Workspace State
  const [tenants, setTenants] = useState<TenantInfo[]>([]);
  const [selectedTenantId, setSelectedTenantId] = useState<string>('');
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [customers, setCustomers] = useState<CustomerRecord[]>([]);
  const [feedData, setFeedData] = useState<DashboardFeedResponse | null>(null);

  // Owner Multi-Line Filter State
  const [selectedWorkerId, setSelectedWorkerId] = useState<string | null>(null);
  const [selectedCustomerId, setSelectedCustomerId] = useState<string | null>(null);
  const [searchPhone, setSearchPhone] = useState<string>('');

  // Active Thread Selection in UI
  const [activeCustomerPhone, setActiveCustomerPhone] = useState<string | null>(null);

  // Auto-Refresh & UI State
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [isSimulationOpen, setIsSimulationOpen] = useState<boolean>(false);
  const [isTeamOpen, setIsTeamOpen] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const isOwnerOrManager = user?.role === 'OWNER' || user?.role === 'MANAGER';

  const handleLogout = useCallback(() => {
    setStoredToken(null);
    setUser(null);
    setTenants([]);
    setSelectedTenantId('');
    setCustomers([]);
    setFeedData(null);
    setSelectedWorkerId(null);
    setSelectedCustomerId(null);
    setSearchPhone('');
    setActiveCustomerPhone(null);
    setError(null);
  }, []);

  // Register global 401 handler
  useEffect(() => {
    setUnauthorizedHandler(handleLogout);
    return () => setUnauthorizedHandler(null);
  }, [handleLogout]);

  // 0. Restore Session on Load
  useEffect(() => {
    const restore = async () => {
      const token = getStoredToken();
      if (!token) {
        setIsCheckingAuth(false);
        return;
      }
      try {
        const profile = await fetchMe();
        setUser(profile);
        setSelectedTenantId(profile.tenant_id);
      } catch {
        setStoredToken(null);
        setUser(null);
      } finally {
        setIsCheckingAuth(false);
      }
    };
    restore();
  }, []);

  // 1. Load Tenants & Health once authenticated
  useEffect(() => {
    if (!user) return;
    const init = async () => {
      try {
        const [healthRes, tenantsRes] = await Promise.all([
          fetchHealth().catch(() => null),
          fetchTenants(),
        ]);
        setHealth(healthRes);
        setTenants(tenantsRes);
        if (tenantsRes.length > 0) {
          setSelectedTenantId(tenantsRes[0].tenant_id);
        }
      } catch (err: any) {
        setError(err.message || 'Failed to initialize ZuvoCloud workspace.');
      }
    };
    init();
  }, [user]);

  // 2. Load Customers when authenticated / tenant changes
  useEffect(() => {
    if (!user || !selectedTenantId) return;
    fetchCustomers(selectedTenantId)
      .then(setCustomers)
      .catch((err) => console.error('Failed to load customers:', err));
  }, [user, selectedTenantId]);

  // 3. Load Role-Scoped Feed Data
  const loadFeed = useCallback(
    async (showSpinner = false) => {
      if (!user || !selectedTenantId) return;
      if (showSpinner) setIsRefreshing(true);

      try {
        const data = await fetchDashboardFeed({
          tenantId: selectedTenantId,
          workerId: isOwnerOrManager ? selectedWorkerId : null,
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
    },
    [user, selectedTenantId, isOwnerOrManager, selectedWorkerId, selectedCustomerId, searchPhone, activeCustomerPhone]
  );

  useEffect(() => {
    if (user) loadFeed(true);
  }, [user, loadFeed]);

  // 4. Polling Engine (every 3 seconds)
  useEffect(() => {
    if (!user || !autoRefresh) return;
    const interval = setInterval(() => {
      loadFeed(false);
    }, 3000);
    return () => clearInterval(interval);
  }, [user, autoRefresh, loadFeed]);

  if (isCheckingAuth) {
    return (
      <div className="min-h-screen bg-slate-950 flex items-center justify-center text-slate-400 text-sm">
        Loading workspace...
      </div>
    );
  }

  if (!user) {
    return (
      <LoginPage
        onLoginSuccess={(loggedInUser) => {
          setUser(loggedInUser);
          setSelectedTenantId(loggedInUser.tenant_id);
        }}
      />
    );
  }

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

  const handleSendOutbound = async (payload: {
    recipient_phone: string;
    message_text: string;
    sender_number_id?: string;
  }) => {
    await sendOutboundMessage(payload);
    await loadFeed(false);
  };

  const handleSimulate = async (payload: {
    phone_number_id: string;
    sender_phone: string;
    sender_name: string;
    message_text: string;
  }) => {
    await simulateInboundMessage(payload);
    await loadFeed(false);
  };

  const currentCustomer =
    customers.find(
      (c) => c.primary_phone === activeCustomerPhone || c.id === selectedCustomerId
    ) || null;

  const currentTenant = tenants.find((t) => t.tenant_id === selectedTenantId);
  const activeLines = currentTenant?.whatsapp_lines || user.assigned_lines || [];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col selection:bg-emerald-500 selection:text-slate-950">
      <Header
        user={user}
        tenants={tenants}
        selectedTenantId={selectedTenantId}
        onSelectTenant={(id) => {
          setSelectedTenantId(id);
          handleResetFilters();
          setActiveCustomerPhone(null);
        }}
        health={health}
        autoRefresh={autoRefresh}
        onToggleAutoRefresh={() => setAutoRefresh(!autoRefresh)}
        isRefreshing={isRefreshing}
        onManualRefresh={() => loadFeed(true)}
        onOpenSimulation={() => setIsSimulationOpen(true)}
        onOpenTeam={() => setIsTeamOpen(true)}
        onLogout={handleLogout}
      />

      <main className="max-w-7xl mx-auto w-full px-4 lg:px-6 py-6 space-y-5 flex-1">
        {error && (
          <div className="bg-rose-500/10 border border-rose-500/30 text-rose-300 p-3 rounded-xl text-xs font-semibold">
            {error}
          </div>
        )}

        {/* Role-Specific Top Section */}
        {isOwnerOrManager ? (
          <>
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
          </>
        ) : (
          <div className="bg-slate-900/80 border border-blue-500/20 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="p-2.5 rounded-xl bg-blue-500/10 text-blue-400 border border-blue-500/20">
                <PhoneCall className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-sm font-bold text-white flex items-center gap-2">
                  <span>My WhatsApp Line{activeLines.length > 1 ? 's' : ''}</span>
                  <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                    Isolated View
                  </span>
                </h2>
                <p className="text-xs text-slate-400">
                  {activeLines.length > 0
                    ? activeLines
                        .map((l) => `${l.display_phone_number} (ID: ${l.meta_phone_number_id})`)
                        .join(' • ')
                    : 'No active WhatsApp line assigned yet. Contact your store owner.'}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-3 text-xs">
              <div className="px-3 py-1.5 rounded-lg bg-slate-950/70 border border-slate-800">
                <span className="text-slate-400">Messages: </span>
                <span className="font-bold text-white">
                  {feedData?.metrics.total_messages_today ?? 0}
                </span>
              </div>
              <div className="px-3 py-1.5 rounded-lg bg-slate-950/70 border border-slate-800">
                <span className="text-slate-400">My Customers: </span>
                <span className="font-bold text-white">
                  {feedData?.metrics.active_customers_count ?? 0}
                </span>
              </div>
              <div className="hidden md:flex items-center gap-1 text-[11px] text-slate-400">
                <ShieldCheck className="h-3.5 w-3.5 text-blue-400" />
                <span>Private to {user.full_name.split(' ')[0]}</span>
              </div>
            </div>
          </div>
        )}

        {/* Three-Column Workspace Layout */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-3">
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

          <div className="lg:col-span-6 space-y-3">
            <ChatTimeline
              messages={feedData?.messages || []}
              selectedCustomerPhone={activeCustomerPhone}
            />

            <ReplyComposer
              lines={activeLines}
              recipientPhone={activeCustomerPhone || ''}
              onSendMessage={handleSendOutbound}
            />
          </div>

          <div className="lg:col-span-3">
            <Customer360Drawer
              customer={currentCustomer}
              messages={feedData?.messages || []}
            />
          </div>
        </div>
      </main>

      <SimulationModal
        isOpen={isSimulationOpen}
        onClose={() => setIsSimulationOpen(false)}
        lines={activeLines}
        customers={customers}
        onSimulate={handleSimulate}
      />

      {user.role === 'OWNER' && (
        <TeamManagementModal
          isOpen={isTeamOpen}
          onClose={() => setIsTeamOpen(false)}
          currentUserId={user.user_id}
          onDataChanged={async () => {
            try {
              const tenantsRes = await fetchTenants();
              setTenants(tenantsRes);
            } catch {
              // ignore refresh error
            }
            loadFeed(false);
          }}
        />
      )}
    </div>
  );
};

import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  KeyRound,
  PhoneCall,
  Plus,
  RefreshCw,
  ShieldCheck,
  UserCheck,
  UserPlus,
  UserX,
  Users,
  X,
} from 'lucide-react';
import { ManagedWhatsAppLine, TeamMemberInfo } from '../types';
import {
  createTeamMember,
  createWhatsAppLine,
  fetchTeamOverview,
  updateTeamMember,
  updateWhatsAppLine,
} from '../services/api';

interface TeamManagementModalProps {
  isOpen: boolean;
  onClose: () => void;
  currentUserId: string;
  onDataChanged: () => void;
}

export const TeamManagementModal: React.FC<TeamManagementModalProps> = ({
  isOpen,
  onClose,
  currentUserId,
  onDataChanged,
}) => {
  const [tab, setTab] = useState<'members' | 'lines'>('members');
  const [members, setMembers] = useState<TeamMemberInfo[]>([]);
  const [lines, setLines] = useState<ManagedWhatsAppLine[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [copiedWebhook, setCopiedWebhook] = useState(false);

  // Add Member Form
  const [mName, setMName] = useState('');
  const [mPhone, setMPhone] = useState('');
  const [mEmail, setMEmail] = useState('');
  const [mPassword, setMPassword] = useState('');
  const [mDesignation, setMDesignation] = useState('Showroom Sales');
  const [mRole, setMRole] = useState<'WORKER' | 'MANAGER'>('WORKER');
  const [mCreateLine, setMCreateLine] = useState(true);
  const [isSavingMember, setIsSavingMember] = useState(false);

  // Quick Reset Password
  const [resetMemberId, setResetMemberId] = useState<string | null>(null);
  const [resetPassword, setResetPassword] = useState('');

  // Add WhatsApp Line Form
  const [lPhone, setLPhone] = useState('');
  const [lPnid, setLPnid] = useState('');
  const [lWabaId, setLWabaId] = useState('');
  const [lLabel, setLLabel] = useState('');
  const [lAssignedUser, setLAssignedUser] = useState('');
  const [lToken, setLToken] = useState('');
  const [isSavingLine, setIsSavingLine] = useState(false);

  // Edit Line Inline Panel
  const [editLineId, setEditLineId] = useState<string | null>(null);
  const [ePhone, setEPhone] = useState('');
  const [ePnid, setEPnid] = useState('');
  const [eWabaId, setEWabaId] = useState('');
  const [eLabel, setELabel] = useState('');
  const [eToken, setEToken] = useState('');

  const webhookUrl = `${window.location.origin}/api/v1/whatsapp/webhook`;

  const loadOverview = useCallback(async () => {
    try {
      setIsLoading(true);
      setError(null);
      const data = await fetchTeamOverview();
      setMembers(data.members);
      setLines(data.whatsapp_lines);
    } catch (err: any) {
      setError(err.message || 'Could not load team settings.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isOpen) {
      setNotice(null);
      setError(null);
      loadOverview();
    }
  }, [isOpen, loadOverview]);

  if (!isOpen) return null;

  const flashNotice = (msg: string) => {
    setNotice(msg);
    setError(null);
    setTimeout(() => setNotice((prev) => (prev === msg ? null : prev)), 4000);
  };

  const handleCopyWebhook = async () => {
    try {
      await navigator.clipboard.writeText(webhookUrl);
      setCopiedWebhook(true);
      setTimeout(() => setCopiedWebhook(false), 2000);
    } catch {
      // ignore clipboard errors
    }
  };

  const handleAddMember = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mName.trim() || !mPhone.trim() || mPassword.length < 6) return;
    try {
      setIsSavingMember(true);
      setError(null);
      await createTeamMember({
        full_name: mName.trim(),
        phone_number: mPhone.trim(),
        email: mEmail.trim() || undefined,
        password: mPassword,
        role: mRole,
        designation: mDesignation.trim() || undefined,
        create_placeholder_line: mCreateLine,
      });
      setMName('');
      setMPhone('');
      setMEmail('');
      setMPassword('');
      setMDesignation('Showroom Sales');
      await loadOverview();
      onDataChanged();
      flashNotice('Team member added! They can sign in immediately with their mobile number.');
    } catch (err: any) {
      setError(err.message || 'Failed to add team member.');
    } finally {
      setIsSavingMember(false);
    }
  };

  const handleToggleMemberActive = async (m: TeamMemberInfo) => {
    try {
      setError(null);
      await updateTeamMember(m.user_id, { is_active: !m.is_active });
      await loadOverview();
      onDataChanged();
      flashNotice(`${m.full_name} ${m.is_active ? 'deactivated' : 'reactivated'}.`);
    } catch (err: any) {
      setError(err.message || 'Failed to update member.');
    }
  };

  const handleResetPassword = async (memberId: string) => {
    if (resetPassword.length < 6) {
      setError('Temporary password must be at least 6 characters.');
      return;
    }
    try {
      setError(null);
      await updateTeamMember(memberId, { new_password: resetPassword });
      setResetMemberId(null);
      setResetPassword('');
      flashNotice('Password updated successfully.');
    } catch (err: any) {
      setError(err.message || 'Failed to reset password.');
    }
  };

  const handleAddLine = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!lPhone.trim()) return;
    try {
      setIsSavingLine(true);
      setError(null);
      await createWhatsAppLine({
        display_phone_number: lPhone.trim(),
        meta_phone_number_id: lPnid.trim() || undefined,
        waba_id: lWabaId.trim() || undefined,
        display_name: lLabel.trim() || undefined,
        assigned_user_id: lAssignedUser || undefined,
        access_token: lToken.trim() || undefined,
      });
      setLPhone('');
      setLPnid('');
      setLWabaId('');
      setLLabel('');
      setLAssignedUser('');
      setLToken('');
      await loadOverview();
      onDataChanged();
      flashNotice('WhatsApp line saved!');
    } catch (err: any) {
      setError(err.message || 'Failed to add WhatsApp line.');
    } finally {
      setIsSavingLine(false);
    }
  };

  const startEditLine = (line: ManagedWhatsAppLine) => {
    setEditLineId(line.number_id);
    setEPhone(line.display_phone_number);
    setEPnid(line.is_placeholder ? '' : line.meta_phone_number_id);
    setEWabaId(line.waba_id && !line.waba_id.includes('PENDING') ? line.waba_id : '');
    setELabel(line.display_name || '');
    setEToken('');
  };

  const handleSaveLineEdit = async (lineId: string) => {
    try {
      setError(null);
      await updateWhatsAppLine(lineId, {
        display_phone_number: ePhone.trim() || undefined,
        meta_phone_number_id: ePnid.trim() || undefined,
        waba_id: eWabaId.trim() || undefined,
        display_name: eLabel.trim() || undefined,
        access_token: eToken.trim() || undefined,
      });
      setEditLineId(null);
      setEToken('');
      await loadOverview();
      onDataChanged();
      flashNotice('WhatsApp line updated.');
    } catch (err: any) {
      setError(err.message || 'Failed to update line.');
    }
  };

  const handleReassignLine = async (lineId: string, newUserId: string) => {
    try {
      setError(null);
      await updateWhatsAppLine(lineId, { assigned_user_id: newUserId });
      await loadOverview();
      onDataChanged();
      flashNotice('WhatsApp line reassigned.');
    } catch (err: any) {
      setError(err.message || 'Failed to reassign line.');
    }
  };

  const handleToggleLineStatus = async (line: ManagedWhatsAppLine) => {
    const nextStatus = line.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE';
    try {
      setError(null);
      await updateWhatsAppLine(line.number_id, { status: nextStatus });
      await loadOverview();
      onDataChanged();
      flashNotice(`Line ${line.display_phone_number} set to ${nextStatus}.`);
    } catch (err: any) {
      setError(err.message || 'Failed to update status.');
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-4xl max-h-[90vh] flex flex-col shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between bg-slate-900/95">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-xl bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
              <Users className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-white">Team & WhatsApp Lines</h2>
              <p className="text-xs text-slate-400">
                Add salesmen by mobile number and connect Meta Cloud API WhatsApp numbers.
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={loadOverview}
              disabled={isLoading}
              className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 transition"
              title="Refresh"
            >
              <RefreshCw className={`h-4 w-4 ${isLoading ? 'animate-spin text-emerald-400' : ''}`} />
            </button>
            <button
              onClick={onClose}
              className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 transition"
              aria-label="Close modal"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Tabs */}
        <div className="px-5 pt-3 border-b border-slate-800 flex items-center gap-2 bg-slate-950/40">
          <button
            onClick={() => setTab('members')}
            className={`px-4 py-2 text-xs font-bold border-b-2 transition ${
              tab === 'members'
                ? 'border-emerald-500 text-emerald-400'
                : 'border-transparent text-slate-400 hover:text-slate-200'
            }`}
          >
            Salesmen & Team ({members.length})
          </button>
          <button
            onClick={() => setTab('lines')}
            className={`px-4 py-2 text-xs font-bold border-b-2 transition ${
              tab === 'lines'
                ? 'border-emerald-500 text-emerald-400'
                : 'border-transparent text-slate-400 hover:text-slate-200'
            }`}
          >
            WhatsApp Numbers ({lines.length})
          </button>
        </div>

        {/* Body */}
        <div className="p-5 overflow-y-auto space-y-5 flex-1">
          {error && (
            <div className="flex items-center gap-2 text-xs p-3 rounded-xl bg-rose-500/10 text-rose-300 border border-rose-500/20">
              <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
              <span>{error}</span>
            </div>
          )}
          {notice && (
            <div className="flex items-center gap-2 text-xs p-3 rounded-xl bg-emerald-500/10 text-emerald-300 border border-emerald-500/20">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
              <span>{notice}</span>
            </div>
          )}

          {tab === 'members' ? (
            <>
              {/* Add Salesman Form */}
              <form
                onSubmit={handleAddMember}
                className="bg-slate-950/60 border border-slate-800 rounded-xl p-4 space-y-3"
              >
                <div className="flex items-center gap-2 text-xs font-bold text-white">
                  <UserPlus className="h-4 w-4 text-emerald-400" />
                  <span>Add Salesman or Manager</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <input
                    required
                    value={mName}
                    onChange={(e) => setMName(e.target.value)}
                    placeholder="Full name (e.g. Amit Sharma)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <input
                    required
                    value={mPhone}
                    onChange={(e) => setMPhone(e.target.value)}
                    placeholder="Mobile (e.g. 8441826877)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <input
                    value={mDesignation}
                    onChange={(e) => setMDesignation(e.target.value)}
                    placeholder="Department (e.g. Showroom Sales)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <input
                    type="email"
                    value={mEmail}
                    onChange={(e) => setMEmail(e.target.value)}
                    placeholder="Email (optional)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <input
                    required
                    minLength={6}
                    type="text"
                    value={mPassword}
                    onChange={(e) => setMPassword(e.target.value)}
                    placeholder="Temp password (min 6 chars)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <select
                    value={mRole}
                    onChange={(e) => setMRole(e.target.value as 'WORKER' | 'MANAGER')}
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  >
                    <option value="WORKER">Salesman (Isolated Inbox)</option>
                    <option value="MANAGER">Manager (All Lines View)</option>
                  </select>
                </div>
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pt-1">
                  <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={mCreateLine}
                      onChange={(e) => setMCreateLine(e.target.checked)}
                      className="rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-emerald-500"
                    />
                    <span>Reserve a WhatsApp line for this mobile number (connect Cloud API later)</span>
                  </label>
                  <button
                    type="submit"
                    disabled={isSavingMember || !mName.trim() || !mPhone.trim() || mPassword.length < 6}
                    className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold transition disabled:opacity-40 flex items-center justify-center gap-1.5"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>{isSavingMember ? 'Adding...' : 'Add Team Member'}</span>
                  </button>
                </div>
              </form>

              {/* Team Table */}
              <div className="space-y-2">
                {members.map((m) => (
                  <div
                    key={m.user_id}
                    className="bg-slate-950/60 border border-slate-800 rounded-xl p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                  >
                    <div className="space-y-0.5">
                      <div className="flex items-center flex-wrap gap-2">
                        <span className="text-sm font-bold text-white">{m.full_name}</span>
                        <span
                          className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${
                            m.role === 'OWNER'
                              ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                              : m.role === 'MANAGER'
                              ? 'bg-amber-500/10 text-amber-300 border-amber-500/20'
                              : 'bg-blue-500/10 text-blue-400 border-blue-500/20'
                          }`}
                        >
                          {m.role === 'WORKER' ? 'SALESMAN' : m.role}
                        </span>
                        {!m.is_active && (
                          <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-rose-500/10 text-rose-300 border border-rose-500/20">
                            DEACTIVATED
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-slate-400">
                        {m.phone_number}
                        {m.email ? ` • ${m.email}` : ''}
                        {m.designation ? ` • ${m.designation}` : ''}
                        {` • ${m.assigned_lines_count} active line${m.assigned_lines_count === 1 ? '' : 's'}`}
                      </p>
                    </div>

                    <div className="flex items-center flex-wrap gap-2">
                      {resetMemberId === m.user_id ? (
                        <div className="flex items-center gap-1.5">
                          <input
                            type="text"
                            value={resetPassword}
                            onChange={(e) => setResetPassword(e.target.value)}
                            placeholder="New password"
                            className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-slate-100 w-32"
                          />
                          <button
                            onClick={() => handleResetPassword(m.user_id)}
                            className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white text-xs font-semibold"
                          >
                            Save
                          </button>
                          <button
                            onClick={() => {
                              setResetMemberId(null);
                              setResetPassword('');
                            }}
                            className="px-2 py-1 rounded-lg bg-slate-800 text-slate-300 text-xs"
                          >
                            Cancel
                          </button>
                        </div>
                      ) : (
                        <button
                          onClick={() => setResetMemberId(m.user_id)}
                          className="flex items-center gap-1 text-xs px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700"
                        >
                          <KeyRound className="h-3 w-3" />
                          <span>Reset Password</span>
                        </button>
                      )}

                      {m.user_id !== currentUserId && (
                        <button
                          onClick={() => handleToggleMemberActive(m)}
                          className={`flex items-center gap-1 text-xs px-2.5 py-1 rounded-lg border ${
                            m.is_active
                              ? 'bg-rose-500/10 hover:bg-rose-500/20 text-rose-300 border-rose-500/20'
                              : 'bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-300 border-emerald-500/20'
                          }`}
                        >
                          {m.is_active ? <UserX className="h-3 w-3" /> : <UserCheck className="h-3 w-3" />}
                          <span>{m.is_active ? 'Deactivate' : 'Activate'}</span>
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <>
              {/* Webhook Helper Banner */}
              <div className="bg-blue-500/10 border border-blue-500/20 rounded-xl p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
                <div className="space-y-0.5">
                  <div className="font-bold text-blue-300 flex items-center gap-1.5">
                    <ShieldCheck className="h-3.5 w-3.5" />
                    <span>Meta Cloud API Webhook URL</span>
                  </div>
                  <code className="text-slate-200 text-[11px] break-all">{webhookUrl}</code>
                </div>
                <button
                  onClick={handleCopyWebhook}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-slate-200 border border-slate-700 shrink-0"
                >
                  <Copy className="h-3.5 w-3.5" />
                  <span>{copiedWebhook ? 'Copied!' : 'Copy URL'}</span>
                </button>
              </div>

              {/* Add WhatsApp Line Form */}
              <form
                onSubmit={handleAddLine}
                className="bg-slate-950/60 border border-slate-800 rounded-xl p-4 space-y-3"
              >
                <div className="flex items-center gap-2 text-xs font-bold text-white">
                  <PhoneCall className="h-4 w-4 text-emerald-400" />
                  <span>Connect WhatsApp Business Number</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <input
                    required
                    value={lPhone}
                    onChange={(e) => setLPhone(e.target.value)}
                    placeholder="Display Number (e.g. 8441826877)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <input
                    value={lPnid}
                    onChange={(e) => setLPnid(e.target.value)}
                    placeholder="Meta Phone Number ID (optional)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <input
                    value={lWabaId}
                    onChange={(e) => setLWabaId(e.target.value)}
                    placeholder="WABA ID (optional)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <input
                    value={lLabel}
                    onChange={(e) => setLLabel(e.target.value)}
                    placeholder="Label (e.g. Showroom Line)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                  <select
                    value={lAssignedUser}
                    onChange={(e) => setLAssignedUser(e.target.value)}
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  >
                    <option value="">Assign to salesman...</option>
                    {members.map((m) => (
                      <option key={m.user_id} value={m.user_id}>
                        {m.full_name} ({m.role === 'WORKER' ? 'Salesman' : m.role})
                      </option>
                    ))}
                  </select>
                  <input
                    type="password"
                    value={lToken}
                    onChange={(e) => setLToken(e.target.value)}
                    placeholder="Custom Access Token (optional, encrypted)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                  />
                </div>
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={isSavingLine || !lPhone.trim()}
                    className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold transition disabled:opacity-40 flex items-center gap-1.5"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>{isSavingLine ? 'Saving...' : 'Save WhatsApp Line'}</span>
                  </button>
                </div>
              </form>

              {/* Lines List */}
              <div className="space-y-2.5">
                {lines.map((line) => (
                  <div
                    key={line.number_id}
                    className="bg-slate-950/60 border border-slate-800 rounded-xl p-3.5 space-y-3"
                  >
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                      <div className="space-y-0.5">
                        <div className="flex items-center flex-wrap gap-2">
                          <span className="text-sm font-bold text-white">
                            {line.display_phone_number}
                          </span>
                          <span
                            className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${
                              line.is_placeholder
                                ? 'bg-amber-500/10 text-amber-300 border-amber-500/20'
                                : 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                            }`}
                          >
                            {line.is_placeholder ? 'Pending Cloud API ID' : 'Cloud API Linked'}
                          </span>
                          {line.has_custom_token && (
                            <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-blue-500/10 text-blue-300 border border-blue-500/20">
                              Encrypted Token
                            </span>
                          )}
                          <span
                            className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${
                              line.status === 'ACTIVE'
                                ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                                : 'bg-slate-800 text-slate-400 border-slate-700'
                            }`}
                          >
                            {line.status}
                          </span>
                        </div>
                        <p className="text-xs text-slate-400">
                          {line.display_name || 'WhatsApp Line'} • Phone ID:{' '}
                          <code className="text-slate-300">{line.meta_phone_number_id}</code>
                          {line.waba_id ? ` • WABA: ${line.waba_id}` : ''}
                        </p>
                      </div>

                      <div className="flex items-center flex-wrap gap-2">
                        <select
                          value={line.worker_id || ''}
                          onChange={(e) => handleReassignLine(line.number_id, e.target.value)}
                          className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-slate-200"
                          title="Assign to team member"
                        >
                          <option value="">Unassigned</option>
                          {members.map((m) => (
                            <option key={m.user_id} value={m.user_id}>
                              {m.full_name}
                            </option>
                          ))}
                        </select>
                        <button
                          onClick={() =>
                            editLineId === line.number_id
                              ? setEditLineId(null)
                              : startEditLine(line)
                          }
                          className="text-xs px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700"
                        >
                          {editLineId === line.number_id ? 'Cancel' : 'Edit / Connect ID'}
                        </button>
                        <button
                          onClick={() => handleToggleLineStatus(line)}
                          className="text-xs px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700"
                        >
                          {line.status === 'ACTIVE' ? 'Pause' : 'Activate'}
                        </button>
                      </div>
                    </div>

                    {editLineId === line.number_id && (
                      <div className="pt-3 border-t border-slate-800 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
                        <input
                          value={ePhone}
                          onChange={(e) => setEPhone(e.target.value)}
                          placeholder="Display phone"
                          className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        />
                        <input
                          value={ePnid}
                          onChange={(e) => setEPnid(e.target.value)}
                          placeholder="Meta Phone Number ID"
                          className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        />
                        <input
                          value={eWabaId}
                          onChange={(e) => setEWabaId(e.target.value)}
                          placeholder="WABA ID"
                          className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        />
                        <input
                          type="password"
                          value={eToken}
                          onChange={(e) => setEToken(e.target.value)}
                          placeholder="New token (optional)"
                          className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        />
                        <button
                          onClick={() => handleSaveLineEdit(line.number_id)}
                          className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold"
                        >
                          Save Changes
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

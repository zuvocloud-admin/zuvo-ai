import React, { useState } from 'react';
import { CheckCircle2, Copy, KeyRound, PhoneCall, Plus, Unlink, UserPlus, AlertCircle } from 'lucide-react';
import { ManagedWhatsAppLine } from '../../types';
import {
  createTeamMember,
  createWhatsAppLine,
  fetchTeamOverview,
  getSession,
  updateTeamMember,
  updateWhatsAppLine,
} from '../../services/api';
import { ErrorBox, Loading, Pill, SectionCard, pretty, useAsync } from './ui';

/** Owner-only live Team & WhatsApp Line management (ported from Repo A into Phase 1 Settings). */
export const TeamLinesPanel: React.FC = () => {
  const session = getSession();
  const isOwner = session?.role === 'OWNER';
  const overview = useAsync(fetchTeamOverview, [isOwner]);
  const [notice, setNotice] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  // Add member
  const [mName, setMName] = useState('');
  const [mPhone, setMPhone] = useState('');
  const [mEmail, setMEmail] = useState('');
  const [mPassword, setMPassword] = useState('');
  const [mRole, setMRole] = useState<'SALES_WORKER' | 'MANAGER'>('SALES_WORKER');
  const [busy, setBusy] = useState(false);

  // Add line
  const [lPhone, setLPhone] = useState('');
  const [lPnid, setLPnid] = useState('');
  const [lWaba, setLWaba] = useState('');
  const [lLabel, setLLabel] = useState('');
  const [lWorker, setLWorker] = useState('');
  const [lToken, setLToken] = useState('');

  // Edit line
  const [editId, setEditId] = useState<string | null>(null);
  const [ePhone, setEPhone] = useState('');
  const [ePnid, setEPnid] = useState('');
  const [eWaba, setEWaba] = useState('');
  const [eToken, setEToken] = useState('');
  const [resetId, setResetId] = useState<string | null>(null);
  const [resetPw, setResetPw] = useState('');

  if (!isOwner) return null;
  if (overview.loading && !overview.data) return <Loading />;
  if (overview.error && !overview.data) return <ErrorBox message={overview.error} onRetry={() => overview.reload()} />;

  const { members, whatsapp_lines: lines } = overview.data!;
  const webhookUrl = `${window.location.origin}/api/v1/whatsapp/webhook`;

  const flash = (msg: string) => {
    setNotice(msg);
    setErr(null);
    setTimeout(() => setNotice((prev) => (prev === msg ? null : prev)), 4000);
  };

  const onCopyWebhook = async () => {
    await navigator.clipboard.writeText(webhookUrl).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const onAddMember = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await createTeamMember({
        full_name: mName.trim(),
        phone_number: mPhone.trim(),
        email: mEmail.trim() || undefined,
        password: mPassword,
        role: mRole,
        create_placeholder_line: false,
      });
      setMName(''); setMPhone(''); setMEmail(''); setMPassword('');
      flash('Team member added.');
      overview.reload(true);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const onAddLine = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await createWhatsAppLine({
        display_phone_number: lPhone.trim(),
        meta_phone_number_id: lPnid.trim() || undefined,
        waba_id: lWaba.trim() || undefined,
        label: lLabel.trim() || undefined,
        assigned_user_id: lWorker || members[0]?.worker_id,
        access_token: lToken.trim() || undefined,
      });
      setLPhone(''); setLPnid(''); setLWaba(''); setLLabel(''); setLToken('');
      flash('WhatsApp line connected.');
      overview.reload(true);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const startEdit = (ln: ManagedWhatsAppLine) => {
    setEditId(ln.number_id);
    setEPhone(ln.display_phone_number);
    setEPnid(ln.meta_phone_number_id);
    setEWaba(ln.waba_id || '');
    setEToken('');
  };

  const saveEdit = async (lnId: string) => {
    setBusy(true);
    setErr(null);
    try {
      await updateWhatsAppLine(lnId, {
        display_phone_number: ePhone.trim(),
        meta_phone_number_id: ePnid.trim(),
        waba_id: eWaba.trim() || undefined,
        access_token: eToken.trim() || undefined,
      });
      setEditId(null);
      setEToken('');
      flash('WhatsApp line updated.');
      overview.reload(true);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const releaseLine = async (lnId: string) => {
    setBusy(true);
    setErr(null);
    try {
      await updateWhatsAppLine(lnId, { release_pnid: true });
      flash('Meta Phone Number ID released and line revoked.');
      overview.reload(true);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-4 py-2.5 text-xs">
        <div className="flex items-center gap-2">
          <PhoneCall className="h-4 w-4 text-brand-600" />
          <span className="font-medium text-slate-700">Meta Webhook URL:</span>
          <code className="font-mono text-slate-900">{webhookUrl}</code>
        </div>
        <button type="button" onClick={onCopyWebhook} className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-100">
          {copied ? <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>

      {err && (
        <div role="alert" className="flex items-center gap-2 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-800">
          <AlertCircle className="h-4 w-4 text-rose-600" /> {err}
        </div>
      )}
      {notice && (
        <div className="flex items-center gap-2 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
          <CheckCircle2 className="h-4 w-4 text-emerald-600" /> {notice}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <SectionCard title="Team members (Owner only)">
          <form onSubmit={onAddMember} className="grid grid-cols-2 gap-3 border-b border-slate-100 p-4">
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Full name *</span>
              <input required className="field" placeholder="e.g. Dilip Saini" value={mName} onChange={(e) => setMName(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Mobile number *</span>
              <input required className="field" placeholder="e.g. 9829012345" value={mPhone} onChange={(e) => setMPhone(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Email (optional)</span>
              <input type="email" className="field" placeholder="name@business.com" value={mEmail} onChange={(e) => setMEmail(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Login password (6+ chars) *</span>
              <input required type="password" minLength={6} className="field" placeholder="Create temp password" value={mPassword} onChange={(e) => setMPassword(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Role</span>
              <select className="field" value={mRole} onChange={(e) => setMRole(e.target.value as 'SALES_WORKER' | 'MANAGER')}>
                <option value="SALES_WORKER">Sales worker (isolated line)</option>
                <option value="MANAGER">Manager (all lines)</option>
              </select>
            </label>
            <div className="flex items-end">
              <button type="submit" disabled={busy} className="btn-primary w-full justify-center">
                <UserPlus className="h-4 w-4" /> Add member
              </button>
            </div>
          </form>
          <ul className="divide-y divide-slate-100">
            {members.map((m) => (
              <li key={m.worker_id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm">
                <div>
                  <p className="font-medium text-slate-900">{m.full_name} {!m.is_active && <span className="text-xs text-rose-600">(Inactive)</span>}</p>
                  <p className="text-xs text-slate-500">{m.phone_number || '—'} · {m.email || 'no email'} · {m.assigned_lines_count} line(s)</p>
                </div>
                <div className="flex items-center gap-1.5">
                  <Pill>{pretty(m.role)}</Pill>
                  {resetId === m.worker_id ? (
                    <>
                      <input type="password" minLength={6} className="field w-28 py-1 text-xs" placeholder="New pass" value={resetPw} onChange={(e) => setResetPw(e.target.value)} />
                      <button type="button" className="btn-primary px-2 py-1 text-xs" onClick={async () => {
                        await updateTeamMember(m.worker_id, { new_password: resetPw });
                        setResetId(null); setResetPw(''); flash('Password reset.');
                      }}>Save</button>
                    </>
                  ) : (
                    <button type="button" title="Reset password" onClick={() => setResetId(m.worker_id)} className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700">
                      <KeyRound className="h-3.5 w-3.5" />
                    </button>
                  )}
                  {m.worker_id !== session?.worker_id && (
                    <button type="button" className="rounded border border-slate-200 px-2 py-0.5 text-xs text-slate-600 hover:bg-slate-50" onClick={async () => {
                      await updateTeamMember(m.worker_id, { is_active: !m.is_active });
                      flash(m.is_active ? 'Member deactivated.' : 'Member reactivated.');
                      overview.reload(true);
                    }}>
                      {m.is_active ? 'Disable' : 'Enable'}
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </SectionCard>

        <SectionCard title="WhatsApp Cloud API lines">
          <form onSubmit={onAddLine} className="grid grid-cols-2 gap-3 border-b border-slate-100 p-4">
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Display phone number *</span>
              <input required className="field font-mono" placeholder="e.g. 918239790941" value={lPhone} onChange={(e) => setLPhone(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Meta Phone Number ID</span>
              <input className="field font-mono" placeholder="15-16 digit Meta ID" value={lPnid} onChange={(e) => setLPnid(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">WABA / Messaging Account ID</span>
              <input className="field font-mono" placeholder="Meta WABA ID" value={lWaba} onChange={(e) => setLWaba(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Label / friendly name</span>
              <input className="field" placeholder="e.g. Dilip Saini" value={lLabel} onChange={(e) => setLLabel(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Assigned team member</span>
              <select className="field" value={lWorker} onChange={(e) => setLWorker(e.target.value)}>
                {members.map((m) => <option key={m.worker_id} value={m.worker_id}>{m.full_name}</option>)}
              </select>
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-600">Custom access token (optional)</span>
              <input type="password" className="field" placeholder="Encrypted per-WABA token" value={lToken} onChange={(e) => setLToken(e.target.value)} />
            </label>
            <button type="submit" disabled={busy} className="btn-primary col-span-2 justify-center">
              <Plus className="h-4 w-4" /> Connect WhatsApp line
            </button>
          </form>
          <ul className="divide-y divide-slate-100">
            {lines.map((ln) => (
              <li key={ln.number_id} className="space-y-2 px-4 py-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-medium text-slate-900">{ln.label || ln.display_phone_number} <span className="font-mono text-xs text-slate-500">({ln.display_phone_number})</span></p>
                    <p className="font-mono text-xs text-slate-500">PNID: {ln.meta_phone_number_id} · WABA: {ln.waba_id || '—'} · {ln.assigned_worker}</p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {ln.has_custom_token && <Pill tone="emerald">Custom token</Pill>}
                    <Pill tone={ln.status === 'ACTIVE' ? 'emerald' : 'slate'}>{ln.status}</Pill>
                    <button type="button" onClick={() => editId === ln.number_id ? setEditId(null) : startEdit(ln)} className="rounded border border-slate-200 px-2 py-0.5 text-xs text-slate-600 hover:bg-slate-50">
                      {editId === ln.number_id ? 'Cancel' : 'Edit'}
                    </button>
                    {ln.status !== 'REVOKED' && (
                      <button type="button" title="Release Meta Phone Number ID" onClick={() => releaseLine(ln.number_id)} className="rounded border border-rose-200 p-1 text-rose-600 hover:bg-rose-50">
                        <Unlink className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
                {editId === ln.number_id && (
                  <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-50 p-2.5">
                    <input className="field text-xs" placeholder="Display phone" value={ePhone} onChange={(e) => setEPhone(e.target.value)} />
                    <input className="field font-mono text-xs" placeholder="Meta Phone Number ID" value={ePnid} onChange={(e) => setEPnid(e.target.value)} />
                    <input className="field font-mono text-xs" placeholder="WABA ID" value={eWaba} onChange={(e) => setEWaba(e.target.value)} />
                    <input type="password" className="field text-xs" placeholder="New token (optional)" value={eToken} onChange={(e) => setEToken(e.target.value)} />
                    <button type="button" disabled={busy} onClick={() => saveEdit(ln.number_id)} className="btn-primary col-span-2 justify-center py-1.5 text-xs">
                      Save changes
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </SectionCard>
      </div>
    </div>
  );
};

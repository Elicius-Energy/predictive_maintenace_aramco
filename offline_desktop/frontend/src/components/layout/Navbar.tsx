import React, { useState, useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import axios from 'axios';
import { useDevice } from '../../contexts/DeviceContext';
import {
  Sliders, LayoutDashboard, FileSpreadsheet, ChevronDown, CloudUpload, Settings2, CheckCircle2, AlertTriangle, RefreshCw, X
} from 'lucide-react';

export const Navbar: React.FC = () => {
  const { devices, selectedDevice, selectedDeviceId, setSelectedDeviceId, getStatusColor } = useDevice();
  const [logoError, setLogoError] = useState(false);
  const [ledlLogoError, setLedlLogoError] = useState(false);

  // Cloud Sync State
  const [syncStatus, setSyncStatus] = useState<any>({
    cloud_url: 'https://power.eliciusenergy.com',
    auth_mode: 'login',
    username: 'admin',
    has_saved_credentials: false,
    total_unsynced: 0,
    unsynced_readings: 0,
  });
  const [syncing, setSyncing] = useState(false);
  const [showSyncModal, setShowSyncModal] = useState(false);
  const [cloudUrl, setCloudUrl] = useState('https://power.eliciusenergy.com');
  const [authMode, setAuthMode] = useState<'login' | 'device_key'>('login');
  const [cloudUser, setCloudUser] = useState('admin');
  const [cloudPass, setCloudPass] = useState('');
  const [deviceKey, setDeviceKey] = useState('');
  const [syncFeedback, setSyncFeedback] = useState<{ ok: boolean; msg: string } | null>(null);

  const fetchSyncStatus = async () => {
    try {
      const res = await axios.get('/api/cloud-sync/status');
      setSyncStatus(res.data);
      if (res.data.cloud_url) setCloudUrl(res.data.cloud_url);
      if (res.data.auth_mode) setAuthMode(res.data.auth_mode);
      if (res.data.username) setCloudUser(res.data.username);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    fetchSyncStatus();
    const id = window.setInterval(fetchSyncStatus, 5000);
    return () => window.clearInterval(id);
  }, []);

  const handleOneClickSync = async () => {
    setSyncFeedback(null);
    if (!syncStatus.has_saved_credentials) {
      setShowSyncModal(true);
      return;
    }
    setSyncing(true);
    try {
      const res = await axios.post('/api/cloud-sync/sync', {});
      setSyncStatus(res.data.status || syncStatus);
      setSyncFeedback({
        ok: true,
        msg: `Synced ${res.data.uploaded_readings} readings (${res.data.deduped_readings} already on cloud).`,
      });
    } catch (err: any) {
      const detail = err.response?.data?.detail || err.message || 'Could not reach cloud server.';
      setSyncFeedback({ ok: false, msg: detail });
      if (err.response?.status === 400) {
        setShowSyncModal(true);
      }
    } finally {
      setSyncing(false);
    }
  };

  const handleSaveAndSync = async (e: React.FormEvent) => {
    e.preventDefault();
    setSyncing(true);
    setSyncFeedback(null);
    try {
      const res = await axios.post('/api/cloud-sync/sync', {
        cloud_url: cloudUrl.trim(),
        auth_mode: authMode,
        username: cloudUser.trim(),
        password: cloudPass || undefined,
        api_key: deviceKey || undefined,
      });
      setSyncStatus(res.data.status || syncStatus);
      setCloudPass('');
      setDeviceKey('');
      setShowSyncModal(false);
      setSyncFeedback({
        ok: true,
        msg: `Synced ${res.data.uploaded_readings} readings to cloud successfully.`,
      });
    } catch (err: any) {
      setSyncFeedback({
        ok: false,
        msg: err.response?.data?.detail || err.message || 'Cloud sync failed. Check internet & credentials.',
      });
    } finally {
      setSyncing(false);
    }
  };

  const statusStyle = selectedDevice
    ? getStatusColor(selectedDevice.status)
    : { dot: 'bg-slate-400', bg: 'bg-slate-50', text: 'text-slate-700', border: 'border-slate-200' };

  return (
    <>
      <header className="sticky top-0 z-40 surface-nav border-b border-slate-200/80 shadow-sm">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="flex items-center justify-between h-16 gap-2">
            {/* Brand Logo & Offline Badge */}
            <div className="flex items-center gap-3">
              {!logoError ? (
                <img
                  src="/Elicius_Logo.png"
                  alt="Elicius Energy Logo"
                  className="h-9 w-auto object-contain"
                  onError={() => setLogoError(true)}
                />
              ) : (
                <div className="flex items-center justify-center h-9 px-2.5 rounded-sm bg-[#1F3A8A] text-white font-bold text-sm tracking-wider">
                  Elicius
                </div>
              )}
              <div className="hidden sm:block border-l border-slate-300 pl-3">
                <div className="text-xs font-bold text-[#1F3A8A] tracking-wider uppercase leading-none">
                  Elicius Energy
                </div>
                <div className="text-[10px] font-bold text-emerald-700 tracking-tight leading-none mt-1">
                  Offline USB Desktop
                </div>
              </div>
              {!ledlLogoError && (
                <img
                  src="/ledl_logo.png"
                  alt="LEDL Logo"
                  className="h-9 w-auto object-contain border-l border-slate-300 pl-3"
                  onError={() => setLedlLogoError(true)}
                />
              )}
            </div>

            {/* Navigation Tabs (No Login / No Users) */}
            <nav className="flex items-center space-x-1 sm:space-x-2">
              <NavLink
                to="/config"
                className={({ isActive }) =>
                  `flex items-center gap-2 px-3 sm:px-4 py-2 rounded-md text-sm font-semibold transition-colors ${
                    isActive ? 'bg-[#1F3A8A] text-white shadow-xs' : 'text-slate-600 hover:text-[#1F3A8A] hover:bg-slate-100'
                  }`
                }
              >
                <Sliders className="w-4 h-4" />
                <span>Configuration</span>
              </NavLink>

              <NavLink
                to="/dashboard"
                className={({ isActive }) =>
                  `flex items-center gap-2 px-3 sm:px-4 py-2 rounded-md text-sm font-semibold transition-colors ${
                    isActive ? 'bg-[#1F3A8A] text-white shadow-xs' : 'text-slate-600 hover:text-[#1F3A8A] hover:bg-slate-100'
                  }`
                }
              >
                <LayoutDashboard className="w-4 h-4" />
                <span>Dashboard</span>
              </NavLink>

              <NavLink
                to="/reports"
                className={({ isActive }) =>
                  `flex items-center gap-2 px-3 sm:px-4 py-2 rounded-md text-sm font-semibold transition-colors ${
                    isActive ? 'bg-[#1F3A8A] text-white shadow-xs' : 'text-slate-600 hover:text-[#1F3A8A] hover:bg-slate-100'
                  }`
                }
              >
                <FileSpreadsheet className="w-4 h-4" />
                <span>Reports</span>
              </NavLink>
            </nav>

            {/* Right Controls: Device Selector + One-Button Send to Cloud */}
            <div className="flex items-center gap-2">
              <div className="relative flex items-center">
                <div className="flex items-center gap-2 surface-control border border-slate-300/80 rounded-lg px-2.5 py-1.5 shadow-2xs">
                  <span className={`w-2.5 h-2.5 rounded-full ${statusStyle.dot} ring-2 ring-white shrink-0`} />
                  <select
                    value={selectedDeviceId}
                    onChange={(e) => setSelectedDeviceId(e.target.value)}
                    className="bg-transparent text-xs font-semibold text-slate-800 pr-5 appearance-none focus:outline-hidden cursor-pointer"
                    title="Select Energy Meter Device"
                  >
                    {devices.map((d) => (
                      <option key={d.device_id} value={d.device_id}>
                        {d.alias || 'Device'} · {d.device_id.slice(0, 6)}…{d.device_id.slice(-6)} ({d.status})
                      </option>
                    ))}
                    {devices.length === 0 && <option value="">Connect USB to auto-detect meter</option>}
                  </select>
                  <ChevronDown className="w-3.5 h-3.5 text-slate-400 absolute right-2 pointer-events-none" />
                </div>
              </div>

              {/* Single Button for Sending to Cloud + Settings Gear */}
              <div className="inline-flex items-center rounded-lg shadow-xs">
                <button
                  type="button"
                  onClick={handleOneClickSync}
                  disabled={syncing}
                  title="Upload locally stored USB readings & studies to the Cloud Dashboard"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-l-lg bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-xs font-bold transition-colors cursor-pointer"
                >
                  {syncing ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <CloudUpload className="w-3.5 h-3.5" />}
                  <span>{syncing ? 'Sending...' : 'Send to Cloud'}</span>
                  {syncStatus.unsynced_readings > 0 && (
                    <span className="px-1.5 py-0.2 rounded-full bg-white/25 text-white text-[10px] font-extrabold">
                      {syncStatus.unsynced_readings}
                    </span>
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => setShowSyncModal(true)}
                  title="Configure Cloud Server URL & Login"
                  className="px-2 py-1.5 rounded-r-lg bg-emerald-700 hover:bg-emerald-800 text-white border-l border-emerald-500/50 transition-colors cursor-pointer"
                >
                  <Settings2 className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>

          {syncFeedback && (
            <div className={`mb-2 px-3 py-1.5 rounded-lg text-xs flex items-center justify-between border ${
              syncFeedback.ok ? 'bg-emerald-50 border-emerald-200 text-emerald-800' : 'bg-rose-50 border-rose-200 text-rose-800'
            }`}>
              <div className="flex items-center gap-1.5 font-semibold">
                {syncFeedback.ok ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" /> : <AlertTriangle className="w-3.5 h-3.5 text-rose-600" />}
                <span>{syncFeedback.msg}</span>
              </div>
              <button onClick={() => setSyncFeedback(null)} className="font-bold px-1 cursor-pointer">×</button>
            </div>
          )}
        </div>
      </header>

      {/* Cloud Sync Credentials Modal (only shown on first setup or gear click) */}
      {showSyncModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4">
          <form onSubmit={handleSaveAndSync} className="bg-white rounded-2xl border border-slate-200 shadow-xl max-w-md w-full p-5 space-y-4 text-xs">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="flex items-center gap-2 font-bold text-sm text-slate-900">
                <CloudUpload className="w-4 h-4 text-emerald-600" />
                <span>Send Offline Data to Cloud</span>
              </div>
              <button type="button" onClick={() => setShowSyncModal(false)} className="text-slate-400 hover:text-slate-700 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div>
              <label className="block font-semibold text-slate-700 mb-1">Cloud Portal URL</label>
              <input
                type="url"
                required
                value={cloudUrl}
                onChange={(e) => setCloudUrl(e.target.value)}
                className="w-full border border-slate-300 rounded-lg p-2 font-medium"
              />
            </div>

            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setAuthMode('login')}
                className={`flex-1 py-1.5 rounded-lg font-bold border cursor-pointer ${
                  authMode === 'login' ? 'bg-[#1F3A8A] text-white border-[#1F3A8A]' : 'bg-slate-50 text-slate-600 border-slate-200'
                }`}
              >
                Cloud Account Login
              </button>
              <button
                type="button"
                onClick={() => setAuthMode('device_key')}
                className={`flex-1 py-1.5 rounded-lg font-bold border cursor-pointer ${
                  authMode === 'device_key' ? 'bg-[#1F3A8A] text-white border-[#1F3A8A]' : 'bg-slate-50 text-slate-600 border-slate-200'
                }`}
              >
                Device API Key
              </button>
            </div>

            {authMode === 'login' ? (
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Cloud Username</label>
                  <input
                    type="text"
                    required
                    value={cloudUser}
                    onChange={(e) => setCloudUser(e.target.value)}
                    className="w-full border border-slate-300 rounded-lg p-2"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Cloud Password</label>
                  <input
                    type="password"
                    placeholder={syncStatus.has_saved_credentials ? '(Saved — leave blank to reuse)' : 'Enter password'}
                    required={!syncStatus.has_saved_credentials}
                    value={cloudPass}
                    onChange={(e) => setCloudPass(e.target.value)}
                    className="w-full border border-slate-300 rounded-lg p-2"
                  />
                </div>
              </div>
            ) : (
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Device / Fleet API Key</label>
                <input
                  type="password"
                  placeholder={syncStatus.has_saved_credentials ? '(Saved — leave blank to reuse)' : 'elicius_live_...'}
                  required={!syncStatus.has_saved_credentials}
                  value={deviceKey}
                  onChange={(e) => setDeviceKey(e.target.value)}
                  className="w-full border border-slate-300 rounded-lg p-2 font-mono"
                />
              </div>
            )}

            <div className="text-[11px] text-slate-500 bg-slate-50 p-2.5 rounded-lg border border-slate-200">
              Unsynced locally: <strong>{syncStatus.unsynced_readings}</strong> readings. Credentials are saved locally so next time <strong>Send to Cloud</strong> works in one click.
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowSyncModal(false)}
                className="px-3 py-1.5 rounded-lg border border-slate-200 font-semibold text-slate-600 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={syncing}
                className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold cursor-pointer"
              >
                {syncing ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <CloudUpload className="w-3.5 h-3.5" />}
                <span>{syncing ? 'Uploading...' : 'Save & Send Now'}</span>
              </button>
            </div>
          </form>
        </div>
      )}
    </>
  );
};

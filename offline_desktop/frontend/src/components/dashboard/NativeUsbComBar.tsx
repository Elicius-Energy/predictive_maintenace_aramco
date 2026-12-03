import React, { useState, useEffect, useRef } from 'react';
import axios from 'axios';
import { Usb, PlugZap, Unplug, RefreshCw, Upload, AlertTriangle } from 'lucide-react';

const BAUD_OPTIONS = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600];

interface NativeUsbComBarProps {
  selectedDeviceId: string;
  onDataImported?: () => void;
}

export const NativeUsbComBar: React.FC<NativeUsbComBarProps> = ({ selectedDeviceId, onDataImported }) => {
  const [ports, setPorts] = useState<Array<{ port: string; description: string }>>([]);
  const [selectedPort, setSelectedPort] = useState<string>('');
  const [baudRate, setBaudRate] = useState<number>(115200);
  const [status, setStatus] = useState<any>({ connected: false, rx_count: 0 });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const loadPorts = async () => {
    try {
      const res = await axios.get('/api/serial/ports');
      const list = res.data?.ports || [];
      setPorts(list);
      if (!selectedPort && list.length > 0) {
        setSelectedPort(list[0].port);
      }
    } catch {
      // ignore
    }
  };

  const loadStatus = async () => {
    try {
      const res = await axios.get('/api/serial/status');
      setStatus(res.data || { connected: false, rx_count: 0 });
      if (res.data?.port && !selectedPort) {
        setSelectedPort(res.data.port);
      }
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadPorts();
    loadStatus();
    const id = window.setInterval(loadStatus, 2000);
    return () => window.clearInterval(id);
  }, []);

  const handleConnect = async () => {
    if (!selectedPort) return;
    setBusy(true);
    setMsg(null);
    try {
      const res = await axios.post('/api/serial/connect', {
        port: selectedPort,
        baud_rate: baudRate,
        fallback_device_id: selectedDeviceId || undefined,
      });
      setStatus(res.data);
    } catch (err: any) {
      setMsg(err.response?.data?.detail || 'Failed to open USB COM port.');
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnect = async () => {
    setBusy(true);
    try {
      const res = await axios.post('/api/serial/disconnect');
      setStatus(res.data);
    } finally {
      setBusy(false);
    }
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setBusy(true);
    setMsg(null);
    try {
      const content = await file.text();
      const res = await axios.post('/api/serial/import-file', {
        content,
        fallback_device_id: selectedDeviceId || undefined,
      });
      setStatus(res.data.status || status);
      setMsg(`Imported ${res.data.inserted} readings from "${file.name}" (${res.data.duplicate} duplicates skipped).`);
      onDataImported?.();
    } catch (err: any) {
      setMsg(err.response?.data?.detail || 'Failed to import log file.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="bg-white p-3.5 rounded-2xl border border-indigo-200/90 shadow-xs space-y-2 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 ${
            status.connected ? 'bg-emerald-600 text-white' : 'bg-[#1F3A8A] text-white'
          }`}>
            <Usb className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-bold text-slate-900 text-sm">USB UART Connection</span>
              {status.connected ? (
                <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-300">
                  <span className="w-2 h-2 rounded-full bg-emerald-600 animate-pulse" />
                  Connected · {status.port} @ {status.baud_rate} baud
                </span>
              ) : (
                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
                  Not Connected
                </span>
              )}
              <span className="text-[11px] font-semibold text-slate-600">
                Packets Logged: <strong className="text-slate-900">{status.rx_count ?? 0}</strong>
              </span>
            </div>
            <p className="text-[11px] text-slate-500">
              Select the meter's UART-to-USB COM port to record data 100% offline into this PC.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-1.5">
            <span className="text-slate-500 font-semibold">Port:</span>
            <select
              value={selectedPort}
              disabled={status.connected || busy}
              onChange={(e) => setSelectedPort(e.target.value)}
              className="bg-transparent font-bold text-slate-800 max-w-[230px] focus:outline-hidden cursor-pointer"
            >
              {ports.length === 0 && <option value="">No USB COM ports detected</option>}
              {ports.map((p) => (
                <option key={p.port} value={p.port}>
                  {p.description}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={loadPorts}
              disabled={status.connected}
              title="Refresh USB COM Ports"
              className="ml-1 text-slate-500 hover:text-[#1F3A8A] disabled:opacity-40 cursor-pointer"
            >
              <RefreshCw className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="flex items-center gap-1 bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-1.5">
            <span className="text-slate-500 font-semibold">Baud:</span>
            <select
              value={baudRate}
              disabled={status.connected || busy}
              onChange={(e) => setBaudRate(Number(e.target.value))}
              className="bg-transparent font-bold text-slate-800 focus:outline-hidden cursor-pointer"
            >
              {BAUD_OPTIONS.map((b) => (
                <option key={b} value={b}>
                  {b}
                </option>
              ))}
            </select>
          </div>

          {!status.connected ? (
            <button
              type="button"
              onClick={handleConnect}
              disabled={busy || !selectedPort}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-[#1F3A8A] hover:bg-blue-900 disabled:opacity-45 text-white font-bold shadow-xs cursor-pointer"
            >
              <PlugZap className="w-3.5 h-3.5" />
              <span>Connect USB</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={handleDisconnect}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 text-white font-bold shadow-xs cursor-pointer"
            >
              <Unplug className="w-3.5 h-3.5" />
              <span>Disconnect</span>
            </button>
          )}

          <input
            ref={fileRef}
            type="file"
            accept=".jsonl,.json,.log,.txt"
            onChange={handleImportFile}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            disabled={busy}
            title="Import a saved .jsonl / .log UART capture file"
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 border border-slate-300 text-slate-700 font-semibold cursor-pointer"
          >
            <Upload className="w-3.5 h-3.5 text-[#1F3A8A]" />
            <span>Import Log</span>
          </button>
        </div>
      </div>

      {(status.last_error || msg) && (
        <div className={`px-3 py-1.5 rounded-lg border flex items-center justify-between ${
          status.last_error ? 'bg-rose-50 border-rose-200 text-rose-800' : 'bg-blue-50 border-blue-200 text-blue-900'
        }`}>
          <span className="flex items-center gap-1.5 font-medium">
            {status.last_error && <AlertTriangle className="w-3.5 h-3.5 text-rose-600 shrink-0" />}
            {status.last_error || msg}
          </span>
          <button onClick={() => setMsg(null)} className="font-bold px-1 cursor-pointer">×</button>
        </div>
      )}
    </div>
  );
};

import React, { useState, useEffect } from 'react';
import axios from 'axios';
import {
  Calculator,
  TrendingUp,
  Zap,
  DollarSign,
  Clock,
  RefreshCw,
  AlertTriangle,
  Leaf
} from 'lucide-react';

interface SmartRoiSectionProps {
  deviceId: string;
}

export const SmartRoiSection: React.FC<SmartRoiSectionProps> = ({ deviceId }) => {
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [roiData, setRoiData] = useState<any>(null);

  const [selectedPresetId, setSelectedPresetId] = useState<string>('right_size_ie4');
  const [motorInvestment, setMotorInvestment] = useState<number>(55000);
  const [installationCost, setInstallationCost] = useState<number>(5000);
  const [tariff, setTariff] = useState<number>(10.0);
  const [annualHours, setAnnualHours] = useState<number>(4500);
  const [candidateEff, setCandidateEff] = useState<number>(94.5);
  const [candidateKw, setCandidateKw] = useState<number>(22.0);

  const [calculatedRoi, setCalculatedRoi] = useState<any>(null);
  const [calcLoading, setCalcLoading] = useState<boolean>(false);

  const fetchSmartRoiContext = async () => {
    if (!deviceId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await axios.get(`/api/devices/${deviceId}/smart-roi`);
      const data = res.data;
      setRoiData(data);

      const defs = data.default_subjective_inputs || {};
      setSelectedPresetId(defs.selected_preset_id || 'ie4_upgrade');
      setMotorInvestment(defs.motor_investment || 55000);
      setInstallationCost(defs.installation_cost || 5000);
      setTariff(defs.electricity_tariff || 10.0);
      setAnnualHours(defs.annual_operating_hours || 4500);
      setCandidateEff(defs.candidate_efficiency_pct || 94.5);
      setCandidateKw(defs.candidate_rating_kw || data.device?.motor_rating_kw || 22.0);
      setCalculatedRoi(data.initial_calculated_roi);
    } catch (err: any) {
      setError(err.response?.data?.detail || 'Unable to load Smart ROI analysis.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchSmartRoiContext();
  }, [deviceId]);

  useEffect(() => {
    if (!roiData) return;
    const timer = setTimeout(async () => {
      setCalcLoading(true);
      try {
        const res = await axios.post(`/api/devices/${deviceId}/smart-roi-calculate`, {
          avg_kw: roiData.telemetry_metrics?.avg_kw || 4.72,
          current_eff: roiData.device?.rated_efficiency_pct || 90.0,
          candidate_eff: candidateEff,
          candidate_kw: candidateKw,
          rated_kw: roiData.device?.motor_rating_kw || 22.0,
          annual_hours: annualHours,
          tariff,
          motor_investment: motorInvestment,
          installation_cost: installationCost,
        });
        setCalculatedRoi(res.data);
      } catch {
        // ignore
      } finally {
        setCalcLoading(false);
      }
    }, 200);
    return () => clearTimeout(timer);
  }, [motorInvestment, installationCost, tariff, annualHours, candidateEff, candidateKw]);

  const handleSelectPreset = (preset: any) => {
    setSelectedPresetId(preset.id);
    setCandidateEff(preset.candidate_efficiency_pct);
    setCandidateKw(preset.candidate_rating_kw);
    setMotorInvestment(preset.estimated_investment);
    setInstallationCost(preset.installation_cost);
  };

  if (loading) {
    return (
      <div className="mt-8 bg-white p-6 rounded-2xl border border-slate-200 shadow-xs flex items-center justify-center gap-3 py-12 text-slate-500">
        <RefreshCw className="w-5 h-5 animate-spin text-[#1F3A8A]" />
        <span className="text-sm font-semibold">Calculating Motor ROI from offline telemetry...</span>
      </div>
    );
  }

  if (error || !roiData) {
    return (
      <div className="mt-8 bg-amber-50 p-6 rounded-2xl border border-amber-200 text-amber-800 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0" />
          <span className="text-sm font-medium">{error || 'Telemetry data insufficient for Smart ROI calculation.'}</span>
        </div>
        <button
          onClick={fetchSmartRoiContext}
          className="px-3 py-1.5 bg-amber-600 text-white rounded-lg text-xs font-semibold hover:bg-amber-700 cursor-pointer"
        >
          Retry
        </button>
      </div>
    );
  }

  const { device, telemetry_metrics, presets } = roiData;
  const isUnderloaded = (telemetry_metrics?.loading_pct || 100) < 45.0;

  return (
    <div className="mt-8 bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden p-6 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-4 border-b border-slate-100">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
              <Calculator className="w-5 h-5 text-[#1F3A8A]" />
              Motor ROI & Energy Optimization
            </h2>
            {device?.motor_rating_kw && (
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
                {device?.motor_make ? `${device.motor_make} • ` : ''}{device.motor_rating_kw} kW Motor
              </span>
            )}
          </div>
          <p className="text-xs text-slate-500 mt-1">
            Calculates financial payback offline using IEC 60034-30-1 motor efficiency curves and measured USB telemetry.
          </p>
        </div>

        <button
          onClick={fetchSmartRoiContext}
          className="self-start sm:self-auto flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700 transition-colors cursor-pointer shadow-2xs"
        >
          <RefreshCw className="w-3.5 h-3.5 text-slate-500" />
          <span>Reload Telemetry</span>
        </button>
      </div>

      {isUnderloaded && (
        <div className="p-3.5 bg-amber-50 border border-amber-300 rounded-xl flex items-start gap-2.5 text-xs text-amber-900">
          <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
          <div>
            <span className="font-bold text-amber-950">Right-Sizing Opportunity Detected: </span>
            {telemetry_metrics?.loading_note}
          </div>
        </div>
      )}

      <div className="space-y-6">
        <div>
          <label className="text-xs font-bold uppercase tracking-wider text-slate-700 block mb-3">
            1. Choose Proposed Upgrade Scenario
          </label>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {presets?.map((preset: any) => {
              const isSelected = selectedPresetId === preset.id;
              return (
                <div
                  key={preset.id}
                  onClick={() => handleSelectPreset(preset)}
                  className={`relative p-4 rounded-xl border-2 transition-all cursor-pointer ${
                    isSelected
                      ? 'border-[#1F3A8A] bg-blue-50/50 shadow-sm ring-1 ring-[#1F3A8A]'
                      : 'border-slate-200 hover:border-slate-300 bg-white hover:bg-slate-50/50'
                  }`}
                >
                  {preset.recommended && (
                    <span className="absolute -top-2.5 right-3 px-2 py-0.5 rounded-full text-[10px] font-black uppercase tracking-wider bg-emerald-600 text-white shadow-xs">
                      ★ Recommended ROI
                    </span>
                  )}
                  <div className="flex items-center justify-between mb-1.5">
                    <span className="font-bold text-sm text-slate-900">{preset.name}</span>
                    <span className="text-xs font-extrabold text-[#1F3A8A]">{preset.candidate_efficiency_pct}% Eff</span>
                  </div>
                  <p className="text-xs text-slate-500 mb-3 leading-relaxed">{preset.description}</p>
                  <div className="pt-2 border-t border-slate-200/80 flex items-center justify-between text-xs">
                    <span className="text-slate-500">Est. Investment:</span>
                    <span className="font-bold text-slate-800">₹{preset.estimated_investment?.toLocaleString()}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="bg-slate-50 p-4 rounded-xl border border-slate-200">
          <div className="flex items-center justify-between mb-3">
            <span className="text-xs font-bold uppercase tracking-wider text-slate-700">
              2. Subjective Parameters (Customize for your Plant)
            </span>
            {calcLoading && (
              <span className="flex items-center gap-1 text-[11px] font-semibold text-blue-600">
                <RefreshCw className="w-3 h-3 animate-spin" /> Recalculating...
              </span>
            )}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 text-xs">
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Motor Investment (₹)</label>
              <input
                type="number"
                step="1000"
                value={motorInvestment}
                onChange={(e) => setMotorInvestment(Math.max(0, parseFloat(e.target.value) || 0))}
                className="w-full bg-white border border-slate-300 rounded-lg p-2 font-semibold text-slate-800"
              />
            </div>
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Installation Cost (₹)</label>
              <input
                type="number"
                step="500"
                value={installationCost}
                onChange={(e) => setInstallationCost(Math.max(0, parseFloat(e.target.value) || 0))}
                className="w-full bg-white border border-slate-300 rounded-lg p-2 font-semibold text-slate-800"
              />
            </div>
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Electricity Tariff (₹/kWh)</label>
              <input
                type="number"
                step="0.1"
                value={tariff}
                onChange={(e) => setTariff(Math.max(0, parseFloat(e.target.value) || 0))}
                className="w-full bg-white border border-slate-300 rounded-lg p-2 font-semibold text-slate-800"
              />
            </div>
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Operating Hours (hrs/yr)</label>
              <input
                type="number"
                step="100"
                value={annualHours}
                onChange={(e) => setAnnualHours(Math.max(0, parseFloat(e.target.value) || 0))}
                className="w-full bg-white border border-slate-300 rounded-lg p-2 font-semibold text-slate-800"
              />
            </div>
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Target Efficiency (%)</label>
              <input
                type="number"
                step="0.1"
                min="50"
                max="99"
                value={candidateEff}
                onChange={(e) => setCandidateEff(Math.min(99, Math.max(50, parseFloat(e.target.value) || 90)))}
                className="w-full bg-white border border-slate-300 rounded-lg p-2 font-semibold text-[#1F3A8A]"
              />
            </div>
          </div>
        </div>

        <div>
          <label className="block text-xs font-bold uppercase tracking-wider text-slate-700 mb-3">
            3. Instant Financial & Energy Return Summary
          </label>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
            <div className="p-4 bg-emerald-50 border border-emerald-200 rounded-xl">
              <div className="flex items-center gap-1.5 text-emerald-800 text-xs font-semibold mb-1">
                <DollarSign className="w-4 h-4 text-emerald-600" />
                <span>Annual Savings</span>
              </div>
              <div className="text-xl font-extrabold text-emerald-700">₹{calculatedRoi?.annual_saving_cost?.toLocaleString() || '0'}</div>
              <span className="text-[10px] text-emerald-600/90 font-medium">per year</span>
            </div>
            <div className="p-4 bg-blue-50 border border-blue-200 rounded-xl">
              <div className="flex items-center gap-1.5 text-blue-900 text-xs font-semibold mb-1">
                <Clock className="w-4 h-4 text-[#1F3A8A]" />
                <span>Simple Payback</span>
              </div>
              <div className="text-xl font-extrabold text-[#1F3A8A]">
                {calculatedRoi?.simple_payback_years ? `${calculatedRoi.simple_payback_years} Yrs` : '--'}
              </div>
              <span className="text-[10px] text-blue-600 font-medium">
                {calculatedRoi?.simple_payback_months ? `~${calculatedRoi.simple_payback_months} Months` : 'No saving'}
              </span>
            </div>
            <div className="p-4 bg-slate-50 border border-slate-200 rounded-xl">
              <div className="flex items-center gap-1.5 text-slate-700 text-xs font-semibold mb-1">
                <TrendingUp className="w-4 h-4 text-slate-500" />
                <span>Monthly Savings</span>
              </div>
              <div className="text-xl font-extrabold text-slate-800">₹{calculatedRoi?.monthly_saving_cost?.toLocaleString() || '0'}</div>
              <span className="text-[10px] text-slate-500 font-medium">per month</span>
            </div>
            <div className="p-4 bg-slate-50 border border-slate-200 rounded-xl">
              <div className="flex items-center gap-1.5 text-slate-700 text-xs font-semibold mb-1">
                <Zap className="w-4 h-4 text-amber-500" />
                <span>Energy Saved</span>
              </div>
              <div className="text-xl font-extrabold text-slate-800">{calculatedRoi?.annual_saving_kwh?.toLocaleString() || '0'}</div>
              <span className="text-[10px] text-slate-500 font-medium">kWh / year</span>
            </div>
            <div className="p-4 bg-slate-50 border border-slate-200 rounded-xl">
              <div className="flex items-center gap-1.5 text-slate-700 text-xs font-semibold mb-1">
                <Leaf className="w-4 h-4 text-emerald-500" />
                <span>CO₂ Avoided</span>
              </div>
              <div className="text-xl font-extrabold text-emerald-700">{calculatedRoi?.co2_reduction_tons || '0'}</div>
              <span className="text-[10px] text-slate-500 font-medium">Tons CO₂ / year</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
export default SmartRoiSection;

import React from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from './contexts/AuthContext';
import { DeviceProvider } from './contexts/DeviceContext';
import { Navbar } from './components/layout/Navbar';
import { AppBackdrop } from './components/layout/AppBackdrop';
import Configuration from './pages/Configuration';
import Dashboard from './pages/Dashboard';
import Reports from './pages/Reports';

export const App: React.FC = () => {
  return (
    <AuthProvider>
      <DeviceProvider>
        <BrowserRouter>
          <div className="relative min-h-screen flex flex-col font-sans text-slate-900">
            <AppBackdrop />
            <div className="relative z-10 flex flex-col flex-1">
              <Navbar />
              <main className="flex-1">
                <Routes>
                  <Route path="/" element={<Navigate to="/dashboard" replace />} />
                  <Route path="/dashboard" element={<Dashboard />} />
                  <Route path="/config" element={<Configuration />} />
                  <Route path="/configuration" element={<Configuration />} />
                  <Route path="/reports" element={<Reports />} />
                  <Route path="*" element={<Navigate to="/dashboard" replace />} />
                </Routes>
              </main>
            </div>
          </div>
        </BrowserRouter>
      </DeviceProvider>
    </AuthProvider>
  );
};

export default App;

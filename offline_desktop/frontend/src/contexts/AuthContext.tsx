import React, { createContext, useContext } from 'react';

export interface OfflineUser {
  username: string;
  role: string;
  must_change_password?: boolean;
}

interface AuthContextType {
  user: OfflineUser;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: () => Promise<void>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<void>;
}

const OFFLINE_ADMIN: OfflineUser = {
  username: 'offline_admin',
  role: 'admin',
  must_change_password: false,
};

const AuthContext = createContext<AuthContextType>({
  user: OFFLINE_ADMIN,
  isAuthenticated: true,
  isLoading: false,
  login: async () => {},
  logout: async () => {},
  refreshSession: async () => {},
});

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <AuthContext.Provider
    value={{
      user: OFFLINE_ADMIN,
      isAuthenticated: true,
      isLoading: false,
      login: async () => {},
      logout: async () => {},
      refreshSession: async () => {},
    }}
  >
    {children}
  </AuthContext.Provider>
);

export const useAuth = () => useContext(AuthContext);

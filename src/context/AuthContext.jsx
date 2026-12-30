import { createContext, useContext, useState, useEffect, useCallback } from 'react';
import api from '../services/api';
import { getFriendlyErrorMessage } from '../services/errors';
import {
  isFirebaseConfigured,
  signInWithGoogle,
  signOutFirebase,
  subscribeFirebaseAuthState,
} from '../services/firebase';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(() => localStorage.getItem('agridiag_token'));
  const [firebaseReady, setFirebaseReady] = useState(!isFirebaseConfigured);
  const [sessionChecked, setSessionChecked] = useState(false);
  const [authError, setAuthError] = useState('');

  const applySession = useCallback((accessToken, userData) => {
    localStorage.setItem('agridiag_token', accessToken);
    api.defaults.headers.common.Authorization = `Bearer ${accessToken}`;
    setToken(accessToken);
    setUser(userData);
    setAuthError('');
    setSessionChecked(true);
  }, []);

  const refreshUser = useCallback(async () => {
    const savedToken = localStorage.getItem('agridiag_token');
    if (!savedToken) {
      delete api.defaults.headers.common.Authorization;
      setToken(null);
      setUser(null);
      setAuthError('');
      setSessionChecked(true);
      return;
    }

    api.defaults.headers.common.Authorization = `Bearer ${savedToken}`;
    setAuthError('');
    try {
      const response = await api.get('/auth/me');
      setUser(response.data);
    } catch (error) {
      if (error.response?.status === 401) {
        localStorage.removeItem('agridiag_token');
        delete api.defaults.headers.common.Authorization;
        setToken(null);
        setUser(null);
      } else {
        setAuthError(getFriendlyErrorMessage(error, 'session'));
      }
    } finally {
      setSessionChecked(true);
    }
  }, []);

  useEffect(() => {
    const unsubscribe = subscribeFirebaseAuthState(() => {
      setFirebaseReady(true);
    });
    return unsubscribe;
  }, []);

  useEffect(() => {
    if (token) {
      refreshUser();
    } else {
      setUser(null);
      setSessionChecked(true);
    }
  }, [refreshUser, token]);

  const login = useCallback(async (email, password) => {
    const response = await api.post('/auth/login', { email, password });
    const { access_token: accessToken, user: userData } = response.data;
    applySession(accessToken, userData);
    return userData;
  }, [applySession]);

  const register = useCallback(async (name, email, password, role) => {
    const response = await api.post('/auth/register', { name, email, password, role });
    const { access_token: accessToken, user: userData } = response.data;
    applySession(accessToken, userData);
    return userData;
  }, [applySession]);

  const loginWithGoogle = useCallback(async () => {
    const firebaseResult = await signInWithGoogle();
    try {
      const response = await api.post('/auth/firebase', {
        id_token: firebaseResult.idToken,
      });
      const { access_token: accessToken, user: userData } = response.data;
      applySession(accessToken, userData);
      return userData;
    } catch (error) {
      if (error.response?.data?.code === 'ACCOUNT_LINK_REQUIRED') {
        const linkError = new Error(error.response.data.detail);
        linkError.code = 'ACCOUNT_LINK_REQUIRED';
        linkError.idToken = firebaseResult.idToken;
        linkError.email = firebaseResult.email;
        throw linkError;
      }
      await signOutFirebase();
      throw error;
    }
  }, [applySession]);

  const linkGoogleAccount = useCallback(async (idToken, password) => {
    const response = await api.post('/auth/firebase/link-account', {
      id_token: idToken,
      password,
    });
    const { access_token: accessToken, user: userData } = response.data;
    applySession(accessToken, userData);
    return userData;
  }, [applySession]);

  const selectRole = useCallback(async role => {
    const response = await api.post('/auth/select-role', { role });
    const { access_token: accessToken, user: userData } = response.data;
    applySession(accessToken, userData);
    return userData;
  }, [applySession]);

  const logout = useCallback(async () => {
    localStorage.removeItem('agridiag_token');
    delete api.defaults.headers.common.Authorization;
    setToken(null);
    setUser(null);
    setAuthError('');
    setSessionChecked(true);
    await signOutFirebase();
  }, []);

  const loading = !firebaseReady || !sessionChecked;
  const authStatus = loading
    ? 'loading'
    : user
      ? 'authenticated'
      : 'unauthenticated';

  const value = {
    user,
    token,
    loading,
    authStatus,
    authError,
    refreshUser,
    login,
    register,
    loginWithGoogle,
    linkGoogleAccount,
    selectRole,
    logout,
    isAuthenticated: authStatus === 'authenticated',
    isFirebaseConfigured,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used within AuthProvider');
  return context;
}

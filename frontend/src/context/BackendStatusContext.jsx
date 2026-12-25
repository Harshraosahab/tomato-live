import { createContext, useCallback, useEffect, useState } from 'react';
import { fetchLiveness, fetchReadiness } from '../services/healthService';

export const BackendStatusContext = createContext(null);

const POLL_INTERVAL_MS = 30000;

export function BackendStatusProvider({ children }) {
  const [state, setState] = useState({
    connection: 'checking', // 'checking' | 'connected' | 'degraded' | 'offline'
    liveness: null,
    readiness: null,
    error: null,
    lastChecked: null,
  });

  const refresh = useCallback(async () => {
    setState((prev) => ({ ...prev, connection: 'checking', error: null }));

    try {
      const liveness = await fetchLiveness();
      try {
        const readinessRes = await fetchReadiness();
        const isReady =
          readinessRes.httpStatus === 200 && readinessRes.data?.status === 'ready';

        setState({
          connection: isReady ? 'connected' : 'degraded',
          liveness,
          readiness: readinessRes.data,
          error: isReady
            ? null
            : 'API server is online, but one or more backing services are unavailable.',
          lastChecked: new Date().toISOString(),
        });
      } catch (readinessError) {
        setState({
          connection: 'degraded',
          liveness,
          readiness: null,
          error: readinessError.message || 'Readiness check failed.',
          lastChecked: new Date().toISOString(),
        });
      }
    } catch (livenessError) {
      setState({
        connection: 'offline',
        liveness: null,
        readiness: null,
        error: livenessError.message || 'Backend server is unreachable.',
        lastChecked: new Date().toISOString(),
      });
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  return (
    <BackendStatusContext.Provider value={{ ...state, refresh }}>
      {children}
    </BackendStatusContext.Provider>
  );
}

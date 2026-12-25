import { useContext } from 'react';
import { BackendStatusContext } from '../context/BackendStatusContext';

export function useBackendStatus() {
  const ctx = useContext(BackendStatusContext);
  if (!ctx) {
    throw new Error('useBackendStatus must be used within a BackendStatusProvider');
  }
  return ctx;
}

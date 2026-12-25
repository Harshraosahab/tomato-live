import apiClient from './apiClient';

/**
 * Fetch basic service metadata from GET /api/v1/.
 */
export async function fetchServiceInfo() {
  const response = await apiClient.get('/');
  return response.data;
}

/**
 * Check lightweight backend liveness via GET /api/v1/health.
 */
export async function fetchLiveness() {
  const response = await apiClient.get('/health');
  return response.data;
}

/**
 * Check real PostgreSQL and Redis readiness via GET /api/v1/health/ready.
 * Because the backend returns HTTP 503 when a dependency is down, we accept
 * 200 and 503 so the UI can inspect per-dependency diagnostics honestly.
 */
export async function fetchReadiness() {
  const response = await apiClient.get('/health/ready', {
    validateStatus: (status) => status === 200 || status === 503,
  });
  return {
    httpStatus: response.status,
    data: response.data,
  };
}

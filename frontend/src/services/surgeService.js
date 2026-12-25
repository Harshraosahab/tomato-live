import apiClient from './apiClient';
import { API_ORIGIN, RIDERS_API_BASE_URL } from '../utils/constants';

export async function fetchAdminSurgeMetrics({ refresh = false } = {}) {
  const response = await apiClient.get(`${API_ORIGIN}/api/admin/dispatch/surge-metrics`, {
    params: refresh ? { refresh: true } : undefined,
  });
  return response.data;
}

export async function fetchRiderDispatchPriority() {
  const response = await apiClient.get(`${RIDERS_API_BASE_URL}/me/dispatch-priority`);
  return response.data;
}

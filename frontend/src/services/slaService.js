import apiClient from './apiClient';
import { API_ORIGIN } from '../utils/constants';

export async function fetchAdminSlaMetrics() {
  const response = await apiClient.get(`${API_ORIGIN}/api/admin/dispatch/sla-metrics`);
  return response.data;
}

export async function fetchAdminSlaOrders({ page = 1, pageSize = 20 } = {}) {
  const response = await apiClient.get(`${API_ORIGIN}/api/admin/dispatch/sla-orders`, {
    params: { page, page_size: pageSize },
  });
  return response.data;
}

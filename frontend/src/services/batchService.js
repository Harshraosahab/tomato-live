import apiClient from './apiClient';
import { API_ORIGIN, RIDERS_API_BASE_URL } from '../utils/constants';

export async function fetchMyBatches() {
  const response = await apiClient.get(`${RIDERS_API_BASE_URL}/me/batches`);
  return response.data;
}

export async function fetchBatchById(batchId) {
  const response = await apiClient.get(`${API_ORIGIN}/api/batches/${batchId}`);
  return response.data;
}

export async function startBatch(batchId) {
  const response = await apiClient.post(`${RIDERS_API_BASE_URL}/me/batches/${batchId}/start`);
  return response.data;
}

export async function markBatchOrderPickedUp(batchId, orderId) {
  const response = await apiClient.post(
    `${RIDERS_API_BASE_URL}/me/batches/${batchId}/orders/${orderId}/picked-up`
  );
  return response.data;
}

export async function markBatchOrderDelivered(batchId, orderId) {
  const response = await apiClient.post(
    `${RIDERS_API_BASE_URL}/me/batches/${batchId}/orders/${orderId}/delivered`
  );
  return response.data;
}

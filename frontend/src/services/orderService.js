import apiClient from './apiClient';
import { ORDERS_API_BASE_URL, RESTAURANTS_API_BASE_URL } from '../utils/constants';

export async function fetchOpenRestaurants({ page = 1, pageSize = 20, q = '' } = {}) {
  const params = { page, page_size: pageSize };
  if (q && q.trim()) params.q = q.trim();
  const response = await apiClient.get(RESTAURANTS_API_BASE_URL, { params });
  return response.data;
}

export async function fetchRestaurantMenu(restaurantId) {
  const response = await apiClient.get(`${RESTAURANTS_API_BASE_URL}/${restaurantId}/menu`);
  return response.data;
}

export async function createOrder(payload, idempotencyKey) {
  const response = await apiClient.post(ORDERS_API_BASE_URL, payload, {
    headers: {
      'Idempotency-Key': idempotencyKey,
    },
  });
  return {
    data: response.data,
    isReplay: response.headers['x-idempotent-replay'] === 'true',
  };
}

export async function fetchOrders({ page = 1, pageSize = 20 } = {}) {
  const response = await apiClient.get(ORDERS_API_BASE_URL, {
    params: { page, page_size: pageSize },
  });
  return response.data;
}

export async function fetchOrderDetail(orderId) {
  const response = await apiClient.get(`${ORDERS_API_BASE_URL}/${orderId}`);
  return response.data;
}

export async function updateOrderStatus(orderId, status) {
  const response = await apiClient.post(`${ORDERS_API_BASE_URL}/${orderId}/status`, {
    status,
  });
  return response.data;
}

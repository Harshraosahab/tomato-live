import apiClient from './apiClient';
import { PAYMENTS_API_BASE_URL } from '../utils/constants';

export async function initiatePayment(orderId) {
  const response = await apiClient.post(`${PAYMENTS_API_BASE_URL}/initiate`, {
    order_id: orderId,
  });
  return response.data;
}

export async function fetchOrderPayments(orderId) {
  const response = await apiClient.get(`${PAYMENTS_API_BASE_URL}/orders/${orderId}`);
  return response.data;
}

export async function simulateSandboxPayment(paymentId, outcome = 'succeeded') {
  const response = await apiClient.post(
    `${PAYMENTS_API_BASE_URL}/${paymentId}/sandbox-simulate`,
    { outcome }
  );
  return response.data;
}

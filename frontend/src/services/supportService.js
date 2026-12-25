import apiClient from './apiClient';
import { SUPPORT_API_BASE_URL } from '../utils/constants';

/**
 * Send a customer support question grounded in authorized PostgreSQL/tracking data.
 */
export async function askSupport({ question, orderId = null, conversationId = null }) {
  const body = { question };
  if (orderId) body.order_id = orderId;
  if (conversationId) body.conversation_id = conversationId;
  const response = await apiClient.post(`${SUPPORT_API_BASE_URL}/ask`, body);
  return response.data;
}

/**
 * List persisted support conversations for the authenticated user.
 */
export async function fetchSupportConversations(limit = 20) {
  const response = await apiClient.get(`${SUPPORT_API_BASE_URL}/conversations`, {
    params: { limit },
  });
  return response.data;
}

/**
 * Fetch bounded message history for a specific authorized support conversation.
 */
export async function fetchSupportConversation(conversationId) {
  const response = await apiClient.get(
    `${SUPPORT_API_BASE_URL}/conversations/${conversationId}`
  );
  return response.data;
}

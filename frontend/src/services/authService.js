import apiClient from './apiClient';
import { AUTH_API_BASE_URL } from '../utils/constants';

export async function registerAccount(payload) {
  const response = await apiClient.post(`${AUTH_API_BASE_URL}/register`, payload, {
    skipAuthHandler: true,
  });
  return response.data;
}

export async function loginAccount(payload) {
  const response = await apiClient.post(`${AUTH_API_BASE_URL}/login`, payload, {
    skipAuthHandler: true,
  });
  return response.data;
}

export async function fetchCurrentUser() {
  const response = await apiClient.get(`${AUTH_API_BASE_URL}/me`);
  return response.data;
}

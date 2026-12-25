import axios from 'axios';
import { API_BASE_URL } from '../utils/constants';
import { getStoredToken } from '../utils/tokenStorage';

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'NETWORK_ERROR', details = [], retryAfter = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
    this.retryAfter = retryAfter;
  }
}

let unauthorizedHandler = null;

/**
 * Register a callback invoked when an authenticated request receives HTTP 401.
 */
export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler;
}

export function normalizeApiError(error) {
  if (error instanceof ApiError) {
    return error;
  }

  if (axios.isAxiosError(error)) {
    if (error.response) {
      const payload = error.response.data;
      if (error.response.status === 429) {
        const rawRetry = error.response.headers?.['retry-after'];
        const parsedRetry = rawRetry != null ? Number.parseInt(String(rawRetry), 10) : NaN;
        const retryAfter = Number.isFinite(parsedRetry) && parsedRetry > 0 ? parsedRetry : null;
        const baseMsg = payload?.error?.message || 'Too many requests. Please try again shortly.';
        const message = retryAfter
          ? `${baseMsg} Retry after ${retryAfter} second${retryAfter === 1 ? '' : 's'}.`
          : baseMsg;
        return new ApiError(message, {
          status: 429,
          code: payload?.error?.code || 'RATE_LIMIT_EXCEEDED',
          details: payload?.error?.details || [],
          retryAfter,
        });
      }
      if (payload && payload.error) {
        return new ApiError(payload.error.message || 'Request failed.', {
          status: error.response.status,
          code: payload.error.code || 'API_ERROR',
          details: payload.error.details || [],
        });
      }
      return new ApiError(`Request failed with status ${error.response.status}.`, {
        status: error.response.status,
        code: 'HTTP_ERROR',
      });
    }

    if (error.code === 'ECONNABORTED') {
      return new ApiError('The backend request timed out.', {
        status: 0,
        code: 'TIMEOUT',
      });
    }

    return new ApiError('Unable to reach the backend server.', {
      status: 0,
      code: 'NETWORK_ERROR',
    });
  }

  return new ApiError(error?.message || 'An unexpected error occurred.', {
    status: 0,
    code: 'UNKNOWN_ERROR',
  });
}

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 10000,
  headers: {
    'Content-Type': 'application/json',
    Accept: 'application/json',
  },
});

apiClient.interceptors.request.use(
  (config) => {
    // Request ID header allows correlating browser calls with backend JSON logs.
    if (!config.headers['X-Request-ID'] && typeof crypto !== 'undefined' && crypto.randomUUID) {
      config.headers['X-Request-ID'] = crypto.randomUUID();
    }

    const token = getStoredToken();
    if (token && !config.headers.Authorization) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(normalizeApiError(error))
);

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    const normalized = normalizeApiError(error);
    const skipAuthHandler = Boolean(error?.config?.skipAuthHandler);
    if (normalized.status === 401 && !skipAuthHandler && typeof unauthorizedHandler === 'function') {
      unauthorizedHandler(normalized);
    }
    return Promise.reject(normalized);
  }
);

export default apiClient;

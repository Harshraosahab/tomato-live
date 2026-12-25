import apiClient from './apiClient';
import { ORDERS_API_BASE_URL } from '../utils/constants';
import { getStoredToken } from '../utils/tokenStorage';

/**
 * Fetch the authoritative JSON tracking snapshot for an order.
 * Reuses the shared Axios client (Authorization header + normalized errors).
 */
export async function fetchOrderTrackingSnapshot(orderId) {
  const response = await apiClient.get(`${ORDERS_API_BASE_URL}/${orderId}/tracking`);
  return response.data;
}

/**
 * Parse complete SSE event blocks from a rolling text buffer.
 * Returns { events: Array<{id, event, data, retry}>, rest: string }.
 */
export function parseSseBuffer(buffer) {
  const normalized = buffer.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const blocks = normalized.split('\n\n');
  const rest = blocks.pop() ?? '';
  const events = [];

  for (const rawBlock of blocks) {
    if (!rawBlock.trim()) continue;
    const lines = rawBlock.split('\n');
    let id = null;
    let event = 'message';
    let retry = null;
    const dataLines = [];

    for (const line of lines) {
      if (line.startsWith(':')) {
        // SSE comment / heartbeat frame.
        continue;
      }
      const colonIdx = line.indexOf(':');
      const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
      let value = colonIdx === -1 ? '' : line.slice(colonIdx + 1);
      if (value.startsWith(' ')) value = value.slice(1);

      if (field === 'id') id = value;
      else if (field === 'event') event = value || 'message';
      else if (field === 'data') dataLines.push(value);
      else if (field === 'retry') {
        const parsed = Number.parseInt(value, 10);
        if (!Number.isNaN(parsed) && parsed >= 0) retry = parsed;
      }
    }

    if (retry !== null && dataLines.length === 0) {
      events.push({ id, event: '__retry__', data: null, retry });
      continue;
    }

    if (dataLines.length === 0) continue;

    const rawData = dataLines.join('\n');
    let parsedData = rawData;
    try {
      parsedData = JSON.parse(rawData);
    } catch {
      // Keep raw string if payload is not valid JSON.
    }
    events.push({ id, event, data: parsedData, retry });
  }

  return { events, rest };
}

/**
 * Subscribe to the authenticated SSE endpoint GET /api/orders/:orderId/track
 * using fetch() + ReadableStream so the JWT stays in the Authorization header
 * (never placed in URL query parameters).
 *
 * Returns a cleanup() function that cancels retries and aborts the active stream.
 */
export function subscribeToOrderTracking(
  orderId,
  {
    onEvent,
    onStatusChange,
    onError,
    initialLastEventId = null,
    maxReconnectAttempts = 8,
  } = {}
) {
  let closed = false;
  let activeController = null;
  let reconnectTimer = null;
  let reconnectAttempts = 0;
  let lastEventId = initialLastEventId;
  let serverRetryMs = null;

  const emitStatus = (status) => {
    if (!closed && typeof onStatusChange === 'function') {
      onStatusChange(status);
    }
  };

  const emitError = (err) => {
    if (!closed && typeof onError === 'function') {
      onError(err);
    }
  };

  const clearTimer = () => {
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  };

  const scheduleReconnect = () => {
    if (closed) return;
    if (reconnectAttempts >= maxReconnectAttempts) {
      emitStatus('error');
      emitError(new Error('Live tracking connection lost after multiple reconnect attempts.'));
      return;
    }
    const baseDelay = serverRetryMs ?? Math.min(1000 * 2 ** reconnectAttempts, 10000);
    reconnectAttempts += 1;
    emitStatus('reconnecting');
    clearTimer();
    reconnectTimer = window.setTimeout(() => {
      connect();
    }, baseDelay);
  };

  const connect = async () => {
    if (closed) return;
    const token = getStoredToken();
    if (!token) {
      emitStatus('error');
      emitError(new Error('Authentication required for live order tracking.'));
      return;
    }

    const controller = new AbortController();
    activeController = controller;
    emitStatus(reconnectAttempts === 0 ? 'connecting' : 'reconnecting');

    const headers = {
      Accept: 'text/event-stream',
      Authorization: `Bearer ${token}`,
    };
    if (lastEventId) {
      headers['Last-Event-ID'] = lastEventId;
    }

    try {
      const response = await fetch(`${ORDERS_API_BASE_URL}/${orderId}/track`, {
        method: 'GET',
        headers,
        signal: controller.signal,
        cache: 'no-store',
      });

      if (!response.ok) {
        let message = `Tracking stream failed (HTTP ${response.status}).`;
        try {
          const payload = await response.json();
          if (payload?.error?.message) message = payload.error.message;
        } catch {
          // Ignore non-JSON error bodies.
        }
        const fatal = response.status === 401 || response.status === 403 || response.status === 404;
        if (fatal) {
          emitStatus('error');
          emitError(new Error(message));
          closed = true;
          return;
        }
        throw new Error(message);
      }

      if (!response.body || typeof response.body.getReader !== 'function') {
        throw new Error('Streaming responses are not supported by this browser.');
      }

      reconnectAttempts = 0;
      serverRetryMs = null;
      emitStatus('connected');

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let reachedTerminal = false;

      while (!closed) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { events, rest } = parseSseBuffer(buffer);
        buffer = rest;

        for (const frame of events) {
          if (frame.retry !== null) {
            serverRetryMs = frame.retry;
          }
          if (frame.event === '__retry__') {
            continue;
          }
          if (frame.id) {
            lastEventId = frame.id;
          }
          if (typeof onEvent === 'function') {
            onEvent(frame);
          }

          const isTerminalSnapshot =
            frame.event === 'tracking_snapshot' && Boolean(frame.data?.is_terminal);
          const isTerminalEvent =
            frame.event === 'order_delivered' || frame.event === 'order_cancelled';

          if (isTerminalSnapshot || isTerminalEvent) {
            reachedTerminal = true;
            closed = true;
            emitStatus('completed');
            try {
              await reader.cancel();
            } catch {
              // Ignore reader cancellation errors.
            }
            return;
          }
        }
      }

      if (!closed && !reachedTerminal) {
        scheduleReconnect();
      }
    } catch (err) {
      if (closed || err?.name === 'AbortError') {
        return;
      }
      scheduleReconnect();
    } finally {
      if (activeController === controller) {
        activeController = null;
      }
    }
  };

  connect();

  return () => {
    closed = true;
    clearTimer();
    if (activeController) {
      activeController.abort();
      activeController = null;
    }
  };
}

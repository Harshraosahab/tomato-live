import { useCallback, useEffect, useRef, useState } from 'react';
import { MessageSquare, Plus, RefreshCw } from 'lucide-react';
import { fetchOrders } from '../../services/orderService';
import {
  askSupport,
  fetchSupportConversation,
  fetchSupportConversations,
} from '../../services/supportService';
import { formatDateTime, formatOrderStatus } from '../../utils/formatters';
import { Alert } from '../ui/Alert';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { SupportInput } from './SupportInput';
import { SupportMessage } from './SupportMessage';
import styles from './SupportChat.module.css';

const SUGGESTED_QUESTIONS = [
  'Where is my order?',
  'Why is my order late?',
  'What is my current order status?',
  'Has a rider been assigned?',
  'What is my estimated delivery time?',
  'Is my payment successful?',
];

export function SupportChat({ initialOrderId = '' }) {
  const [orders, setOrders] = useState([]);
  const [selectedOrderId, setSelectedOrderId] = useState(initialOrderId);
  const [conversations, setConversations] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [question, setQuestion] = useState('');
  const [loading, setLoading] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [error, setError] = useState('');
  const [lastFailedQuestion, setLastFailedQuestion] = useState('');

  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, loading]);

  const loadSidebar = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const [orderData, convData] = await Promise.all([
        fetchOrders({ page: 1, pageSize: 20 }).catch(() => ({ items: [] })),
        fetchSupportConversations(20).catch(() => []),
      ]);
      setOrders(orderData.items || []);
      setConversations(Array.isArray(convData) ? convData : []);
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSidebar();
  }, [loadSidebar]);

  const handleSelectConversation = async (convId) => {
    setError('');
    setLastFailedQuestion('');
    try {
      const detail = await fetchSupportConversation(convId);
      setConversationId(detail.id);
      if (detail.order_id) setSelectedOrderId(detail.order_id);
      setMessages(detail.messages || []);
    } catch (err) {
      setError(err.message || 'Unable to load conversation history.');
    }
  };

  const handleNewConversation = () => {
    setConversationId(null);
    setMessages([]);
    setError('');
    setLastFailedQuestion('');
  };

  const sendQuestion = async (text) => {
    const trimmed = text.trim();
    if (!trimmed || loading) return;

    setLoading(true);
    setError('');
    setLastFailedQuestion('');
    setQuestion('');

    const optimisticUserMsg = {
      id: `local-user-${Date.now()}`,
      sender_role: 'user',
      content: trimmed,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUserMsg]);

    try {
      const res = await askSupport({
        question: trimmed,
        orderId: selectedOrderId || null,
        conversationId,
      });
      setConversationId(res.conversation_id);
      if (res.order_id && !selectedOrderId) {
        setSelectedOrderId(res.order_id);
      }

      const assistantMsg = {
        id: `local-ai-${Date.now()}`,
        sender_role: 'assistant',
        content: res.answer,
        order_id: res.order_id,
        order_status: res.order_status,
        external_status: res.external_status,
        eta: res.eta,
        delay_classification: res.delay_classification,
        tools_used: res.tools_used,
        grounded_in_order_data: res.grounded_in_order_data,
        provider: res.provider,
        created_at: res.created_at || new Date().toISOString(),
      };
      setMessages((prev) => [...prev, assistantMsg]);
      loadSidebar();
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== optimisticUserMsg.id));
      setLastFailedQuestion(trimmed);
      setError(err.message || 'Unable to get a support response right now.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className={styles.layout}>
      <Card padding="sm" className={styles.sidebar}>
        <div className={styles.sidebarHeader}>
          <span className={styles.sidebarTitle}>Conversations</span>
          <Button variant="ghost" size="sm" onClick={handleNewConversation} title="New chat">
            <Plus size={14} aria-hidden="true" />
            New
          </Button>
        </div>

        {historyLoading ? (
          <p className={styles.convMeta}>Loading history…</p>
        ) : conversations.length === 0 ? (
          <p className={styles.convMeta}>No past conversations yet.</p>
        ) : (
          <div className={styles.convList}>
            {conversations.map((conv) => (
              <button
                key={conv.id}
                type="button"
                className={`${styles.convItem} ${
                  conv.id === conversationId ? styles.convItemActive : ''
                }`}
                onClick={() => handleSelectConversation(conv.id)}
              >
                <span className={styles.convTitle}>
                  {conv.order_id ? `Order ${String(conv.order_id).slice(0, 8)}` : 'General Support'}
                </span>
                <span className={styles.convMeta}>
                  {conv.message_count} msg{conv.message_count === 1 ? '' : 's'} ·{' '}
                  {formatDateTime(conv.updated_at)}
                </span>
              </button>
            ))}
          </div>
        )}
      </Card>

      <Card padding="none" className={styles.chatShell}>
        <div className={styles.chatHeader}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <MessageSquare size={17} aria-hidden="true" />
            <strong style={{ fontSize: '14.5px' }}>Order Support Assistant</strong>
          </div>
          <select
            className={styles.orderSelect}
            aria-label="Order context"
            value={selectedOrderId}
            onChange={(e) => setSelectedOrderId(e.target.value)}
            disabled={loading}
          >
            <option value="">Auto-detect active order</option>
            {orders.map((o) => (
              <option key={o.id} value={o.id}>
                {o.restaurant_name || 'Restaurant'} — {formatOrderStatus(o.status)} ({o.id.slice(0, 8)})
              </option>
            ))}
          </select>
        </div>

        {error && (
          <div style={{ padding: '10px 16px 0' }}>
            <Alert tone="danger" title="Support request failed">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px', flexWrap: 'wrap' }}>
                <span>{error}</span>
                {lastFailedQuestion && (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => sendQuestion(lastFailedQuestion)}
                    disabled={loading}
                  >
                    <RefreshCw size={13} aria-hidden="true" />
                    Retry
                  </Button>
                )}
              </div>
            </Alert>
          </div>
        )}

        <div className={styles.messagesPane}>
          {messages.length === 0 ? (
            <div className={styles.emptyWrap}>
              <strong>Ask about any of your orders</strong>
              <span>
                Answers are grounded in your real order status, payment records, dispatch
                assignment, live GPS freshness, and approximate ETA via authorized backend tools.
              </span>
            </div>
          ) : (
            messages.map((msg) => <SupportMessage key={msg.id} message={msg} />)
          )}

          {loading && (
            <div className={`${styles.messageRow} ${styles.assistantRow}`}>
              <div className={`${styles.bubble} ${styles.assistantBubble}`}>
                Checking your authorized order data…
              </div>
            </div>
          )}
          <div ref={endRef} />
        </div>

        <div className={styles.suggestions}>
          {SUGGESTED_QUESTIONS.map((q) => (
            <button
              key={q}
              type="button"
              className={styles.suggestionBtn}
              disabled={loading}
              onClick={() => sendQuestion(q)}
            >
              {q}
            </button>
          ))}
        </div>

        <SupportInput
          value={question}
          onChange={setQuestion}
          onSubmit={sendQuestion}
          disabled={loading}
          loading={loading}
        />
      </Card>
    </div>
  );
}

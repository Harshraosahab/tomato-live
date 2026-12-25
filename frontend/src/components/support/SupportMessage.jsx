import { formatDateTime, formatOrderStatus, getStatusBadgeTone } from '../../utils/formatters';
import { Badge } from '../ui/Badge';
import styles from './SupportChat.module.css';

export function SupportMessage({ message }) {
  const isUser = message.sender_role === 'user';
  const delayCategory = message.delay_classification?.category || message.delay_category;
  const eta = message.eta;
  const orderStatus = message.order_status;

  return (
    <div className={`${styles.messageRow} ${isUser ? styles.userRow : styles.assistantRow}`}>
      <div className={`${styles.bubble} ${isUser ? styles.userBubble : styles.assistantBubble}`}>
        <div>{message.content}</div>

        {!isUser && (orderStatus || eta || delayCategory || message.grounded_in_order_data !== undefined) && (
          <div className={styles.metaBadges}>
            {orderStatus && (
              <Badge tone={getStatusBadgeTone(orderStatus)}>
                Status: {formatOrderStatus(orderStatus)}
              </Badge>
            )}
            {message.external_status && (
              <Badge tone="neutral">{message.external_status}</Badge>
            )}
            {eta?.estimated_minutes != null && (
              <Badge tone="info">ETA ~{eta.estimated_minutes} min (approx)</Badge>
            )}
            {delayCategory && delayCategory !== 'NO_DELAY_DETECTED' && (
              <Badge tone="warning">{delayCategory}</Badge>
            )}
            {delayCategory === 'NO_DELAY_DETECTED' && (
              <Badge tone="success">No Delay Detected</Badge>
            )}
            <Badge tone={message.grounded_in_order_data ? 'success' : 'neutral'}>
              {message.grounded_in_order_data ? 'Order-data grounded' : 'General response'}
            </Badge>
          </div>
        )}

        {!isUser && message.provider && (
          <div className={styles.metaDetail}>
            Engine:{' '}
            {message.provider === 'deterministic_fallback'
              ? 'Deterministic support engine (no external LLM configured)'
              : message.provider}
            {Array.isArray(message.tools_used) && message.tools_used.length > 0 && (
              <> · Tools: {message.tools_used.join(', ')}</>
            )}
          </div>
        )}
      </div>

      <span className={styles.timestamp}>
        {isUser ? 'You' : 'Support Assistant'} · {formatDateTime(message.created_at)}
      </span>
    </div>
  );
}

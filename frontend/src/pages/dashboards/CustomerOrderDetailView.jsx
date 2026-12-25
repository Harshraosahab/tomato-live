import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, RefreshCw } from 'lucide-react';
import { fetchOrderDetail } from '../../services/orderService';
import {
  formatCurrency,
  formatDateTime,
  formatOrderStatus,
  getStatusBadgeTone,
} from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import styles from './Ordering.module.css';

export function CustomerOrderDetailView() {
  const { orderId } = useParams();
  const [order, setOrder] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadOrder = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await fetchOrderDetail(orderId);
      setOrder(data);
    } catch (err) {
      setError(err.message || 'Unable to load order details.');
    } finally {
      setLoading(false);
    }
  }, [orderId]);

  useEffect(() => {
    loadOrder();
  }, [loadOrder]);

  if (loading) {
    return (
      <Card padding="md">
        <p className={styles.restDesc}>Loading order details...</p>
      </Card>
    );
  }

  if (error || !order) {
    return (
      <>
        <Alert tone="danger" title="Order unavailable">
          {error || 'Order not found.'}
        </Alert>
        <Link to="/dashboard/customer/orders">
          <Button variant="secondary" size="sm">
            <ArrowLeft size={14} aria-hidden="true" />
            Back to My Orders
          </Button>
        </Link>
      </>
    );
  }

  return (
    <>
      <div className={styles.toolbar}>
        <Link to="/dashboard/customer/orders">
          <Button variant="ghost" size="sm">
            <ArrowLeft size={14} aria-hidden="true" />
            Back to My Orders
          </Button>
        </Link>
        <Button variant="secondary" size="sm" onClick={loadOrder}>
          <RefreshCw size={14} aria-hidden="true" />
          Refresh Status
        </Button>
      </div>

      <Card padding="md" className={styles.orderCard}>
        <div className={styles.orderHeader}>
          <div>
            <h2 className={styles.restName}>{order.restaurant_name}</h2>
            <p className={styles.orderId}>Order ID: {order.id}</p>
          </div>
          <Badge tone={getStatusBadgeTone(order.status)}>
            {formatOrderStatus(order.status)}
          </Badge>
        </div>

        <div className={styles.orderMetaRow}>
          <span>Delivery address: {order.delivery_address}</span>
          <span>Payment status: {formatOrderStatus(order.payment_status)}</span>
          <span>Placed: {formatDateTime(order.created_at)}</span>
        </div>
      </Card>

      <div className={styles.menuLayout}>
        <Card padding="md" className={styles.orderCard}>
          <h3 className={styles.restName}>Ordered Items</h3>
          <ul className={styles.itemBulletList}>
            {order.items.map((item) => (
              <li key={item.id} className={styles.itemBulletRow}>
                <span>
                  {item.quantity}× {item.menu_item_name || item.menu_item_id}
                </span>
                <strong>{formatCurrency(item.item_subtotal)}</strong>
              </li>
            ))}
          </ul>
          <div className={styles.summaryRow}>
            <span>Subtotal</span>
            <span>{formatCurrency(order.subtotal)}</span>
          </div>
          <div className={styles.summaryRow}>
            <span>Delivery Fee</span>
            <span>{formatCurrency(order.delivery_fee)}</span>
          </div>
          <div className={styles.summaryTotal}>
            <span>Total</span>
            <span>{formatCurrency(order.total)}</span>
          </div>
        </Card>

        <Card padding="md" className={styles.summaryCard}>
          <h3 className={styles.restName}>Status Timeline</h3>
          {order.status_history && order.status_history.length > 0 ? (
            <ul className={styles.timeline}>
              {order.status_history.map((entry) => (
                <li key={entry.id} className={styles.timelineStep}>
                  <span className={styles.timelineDot} aria-hidden="true" />
                  <div className={styles.timelineContent}>
                    <span className={styles.timelineTitle}>
                      {entry.previous_status
                        ? `${formatOrderStatus(entry.previous_status)} → ${formatOrderStatus(
                            entry.new_status
                          )}`
                        : `Order Created (${formatOrderStatus(entry.new_status)})`}
                    </span>
                    <span className={styles.timelineMeta}>
                      {formatDateTime(entry.created_at)}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className={styles.restDesc}>No status history entries recorded yet.</p>
          )}
        </Card>
      </div>
    </>
  );
}

import { useCallback, useEffect, useState } from 'react';
import { ClipboardList, RefreshCw } from 'lucide-react';
import { fetchOrders, updateOrderStatus } from '../../services/orderService';
import {
  formatCurrency,
  formatDateTime,
  formatOrderStatus,
  getPaymentBadgeTone,
  getStatusBadgeTone,
} from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './Ordering.module.css';

const TRANSITION_LABELS = {
  confirmed: 'Confirm Order',
  preparing: 'Start Preparing',
  ready_for_pickup: 'Mark Ready for Pickup',
  cancelled: 'Cancel Order',
};

export function RestaurantOrdersView() {
  const [orders, setOrders] = useState([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [updatingId, setUpdatingId] = useState(null);
  const [error, setError] = useState('');
  const [actionMessage, setActionMessage] = useState(null);

  const loadOrders = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await fetchOrders({ page, pageSize: 15 });
      setOrders(data.items || []);
      setTotal(data.total || 0);
      setTotalPages(data.total_pages || 0);
    } catch (err) {
      setError(err.message || 'Unable to load restaurant orders.');
    } finally {
      setLoading(false);
    }
  }, [page]);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  const handleTransition = async (orderId, nextStatus) => {
    setActionMessage(null);
    setUpdatingId(`${orderId}:${nextStatus}`);
    try {
      const updated = await updateOrderStatus(orderId, nextStatus);
      setOrders((prev) =>
        prev.map((item) => (item.id === orderId ? updated : item))
      );
      setActionMessage({
        tone: 'success',
        text: `Order updated to ${formatOrderStatus(updated.status)}.`,
      });
    } catch (err) {
      setActionMessage({
        tone: 'danger',
        text: err.message || 'Could not update order status.',
      });
    } finally {
      setUpdatingId(null);
    }
  };

  return (
    <>
      <div className={styles.toolbar}>
        <span className={styles.noteText}>
          {total > 0
            ? `${total} order${total === 1 ? '' : 's'} for your restaurant`
            : 'Orders scoped to your restaurant account'}
        </span>
        <Button variant="ghost" size="sm" onClick={loadOrders} disabled={loading}>
          <RefreshCw size={14} aria-hidden="true" />
          Refresh
        </Button>
      </div>

      {error && (
        <Alert tone="danger" title="Could not load orders">
          {error}
        </Alert>
      )}

      {actionMessage && (
        <Alert tone={actionMessage.tone}>{actionMessage.text}</Alert>
      )}

      {loading ? (
        <Card padding="md">
          <p className={styles.restDesc}>Loading incoming orders...</p>
        </Card>
      ) : orders.length === 0 ? (
        <EmptyState
          icon={ClipboardList}
          plannedLabel="Restaurant Orders"
          title="No incoming orders"
          description="Orders placed against your restaurant will appear here with controls to confirm, prepare, and mark orders ready for pickup."
        />
      ) : (
        <>
          <div className={styles.orderList}>
            {orders.map((order) => (
              <Card key={order.id} padding="md" className={styles.orderCard}>
                <div className={styles.orderHeader}>
                  <div>
                    <h3 className={styles.restName}>{order.restaurant_name}</h3>
                    <p className={styles.orderId}>Order ID: {order.id}</p>
                  </div>
                  <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                    <Badge tone={getStatusBadgeTone(order.status)}>
                      Order: {formatOrderStatus(order.status)}
                    </Badge>
                    <Badge tone={getPaymentBadgeTone(order.payment_status)}>
                      Payment: {formatOrderStatus(order.payment_status)}
                    </Badge>
                  </div>
                </div>

                <ul className={styles.itemBulletList}>
                  {order.items.map((item) => (
                    <li key={item.id} className={styles.itemBulletRow}>
                      <span>
                        {item.quantity}× {item.menu_item_name || item.menu_item_id}
                      </span>
                      <span>{formatCurrency(item.item_subtotal)}</span>
                    </li>
                  ))}
                </ul>

                <div className={styles.orderMetaRow}>
                  <span>
                    Total: <strong>{formatCurrency(order.total)}</strong>
                  </span>
                  <span>Address: {order.delivery_address}</span>
                  <span>Placed: {formatDateTime(order.created_at)}</span>
                </div>

                {order.allowed_next_statuses && order.allowed_next_statuses.length > 0 ? (
                  <div className={styles.actionRow}>
                    {order.allowed_next_statuses.map((nextStatus) => {
                      const isCancel = nextStatus === 'cancelled';
                      const blockedByPayment =
                        nextStatus === 'confirmed' && order.payment_status !== 'successful';
                      const key = `${order.id}:${nextStatus}`;
                      return (
                        <Button
                          key={nextStatus}
                          variant={isCancel ? 'secondary' : 'primary'}
                          size="sm"
                          loading={updatingId === key}
                          disabled={updatingId !== null || blockedByPayment}
                          title={
                            blockedByPayment
                              ? 'Order cannot be accepted until payment succeeds'
                              : undefined
                          }
                          onClick={() => handleTransition(order.id, nextStatus)}
                        >
                          {TRANSITION_LABELS[nextStatus] || formatOrderStatus(nextStatus)}
                        </Button>
                      );
                    })}
                    {order.status === 'pending' && order.payment_status !== 'successful' && (
                      <span className={styles.noteText}>
                        Awaiting verified payment before accepting.
                      </span>
                    )}
                  </div>
                ) : (
                  <p className={styles.noteText}>
                    No further restaurant-controlled transitions available from{' '}
                    <strong>{formatOrderStatus(order.status)}</strong>.
                  </p>
                )}
              </Card>
            ))}
          </div>

          {totalPages > 1 && (
            <div className={styles.paginationRow}>
              <span>
                Page {page} of {totalPages}
              </span>
              <div className={styles.qtyControls}>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => p - 1)}
                >
                  Previous
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </>
  );
}

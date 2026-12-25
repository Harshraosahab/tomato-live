import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Clock, MapPin, RefreshCw } from 'lucide-react';
import { fetchOrders } from '../../services/orderService';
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

export function CustomerOrdersView() {
  const [orders, setOrders] = useState([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadOrders = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await fetchOrders({ page, pageSize: 10 });
      setOrders(data.items || []);
      setTotal(data.total || 0);
      setTotalPages(data.total_pages || 0);
    } catch (err) {
      setError(err.message || 'Unable to load your orders.');
    } finally {
      setLoading(false);
    }
  }, [page]);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  return (
    <>
      <div className={styles.toolbar}>
        <span className={styles.noteText}>
          {total > 0 ? `${total} total order${total === 1 ? '' : 's'}` : 'Your order history'}
        </span>
        <Button variant="ghost" size="sm" onClick={loadOrders} disabled={loading}>
          <RefreshCw size={14} aria-hidden="true" />
          Refresh
        </Button>
      </div>

      {error && (
        <Alert tone="danger" title="Failed to load orders">
          {error}
        </Alert>
      )}

      {loading ? (
        <Card padding="md">
          <p className={styles.restDesc}>Loading orders...</p>
        </Card>
      ) : orders.length === 0 ? (
        <EmptyState
          icon={Clock}
          plannedLabel="Orders"
          title="No orders yet"
          description="You haven't placed any orders yet. Browse open restaurants to place your first order."
          action={
            <Link to="/dashboard/customer/restaurants">
              <Button variant="primary" size="sm">
                Browse Restaurants
              </Button>
            </Link>
          }
        />
      ) : (
        <>
          <div className={styles.orderList}>
            {orders.map((order) => (
              <Card key={order.id} padding="md" className={styles.orderCard}>
                <div className={styles.orderHeader}>
                  <div>
                    <h3 className={styles.restName}>{order.restaurant_name || 'Restaurant'}</h3>
                    <p className={styles.orderId}>{order.id}</p>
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

                <div className={styles.orderMetaRow}>
                  <span>
                    Total: <strong>{formatCurrency(order.total)}</strong>
                  </span>
                  <span>Items: {order.items?.length || 0}</span>
                  <span>Placed: {formatDateTime(order.created_at)}</span>
                </div>

                <div className={styles.actionRow}>
                  <Link to={`/dashboard/customer/orders/${order.id}`}>
                    <Button
                      variant={
                        order.payment_status !== 'successful' && order.status !== 'cancelled'
                          ? 'primary'
                          : 'secondary'
                      }
                      size="sm"
                    >
                      {order.payment_status !== 'successful' && order.status !== 'cancelled'
                        ? 'Pay & View Details'
                        : 'View Details & Timeline'}
                    </Button>
                  </Link>
                  {order.status !== 'cancelled' && (
                    <Link to={`/dashboard/customer/orders/${order.id}/track`}>
                      <Button variant="ghost" size="sm">
                        <MapPin size={14} aria-hidden="true" />
                        Track Live
                      </Button>
                    </Link>
                  )}
                </div>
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

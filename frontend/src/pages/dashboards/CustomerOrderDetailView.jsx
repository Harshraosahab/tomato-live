import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, CreditCard, MapPin, MessageSquare, RefreshCw } from 'lucide-react';
import { fetchOrderDetail } from '../../services/orderService';
import {
  fetchOrderPayments,
  initiatePayment,
  simulateSandboxPayment,
} from '../../services/paymentService';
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
import styles from './Ordering.module.css';

export function CustomerOrderDetailView() {
  const { orderId } = useParams();
  const [order, setOrder] = useState(null);
  const [paymentSummary, setPaymentSummary] = useState(null);
  const [activePayment, setActivePayment] = useState(null);
  const [loading, setLoading] = useState(true);
  const [payLoading, setPayLoading] = useState(false);
  const [simOutcomeLoading, setSimOutcomeLoading] = useState(null);
  const [error, setError] = useState('');
  const [paymentMessage, setPaymentMessage] = useState(null);

  const loadOrderAndPayments = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [orderData, payData] = await Promise.all([
        fetchOrderDetail(orderId),
        fetchOrderPayments(orderId),
      ]);
      setOrder(orderData);
      setPaymentSummary(payData);
      const pending = (payData.payments || []).find(
        (p) => p.payment_status === 'pending'
      );
      setActivePayment(pending || null);
    } catch (err) {
      setError(err.message || 'Unable to load order details.');
    } finally {
      setLoading(false);
    }
  }, [orderId]);

  useEffect(() => {
    loadOrderAndPayments();
  }, [loadOrderAndPayments]);

  const handleInitiatePayment = async () => {
    if (payLoading || !order) return;
    setPayLoading(true);
    setPaymentMessage(null);
    try {
      const initiated = await initiatePayment(order.id);
      setActivePayment(initiated);
      setPaymentMessage({
        tone: 'info',
        title: 'Sandbox payment initiated (no real charge)',
        text: `Payment reference ${initiated.id} created for ${formatCurrency(
          initiated.amount
        )}. Trigger a signed sandbox webhook below to simulate success or failure.`,
      });
      const payData = await fetchOrderPayments(order.id);
      setPaymentSummary(payData);
    } catch (err) {
      setPaymentMessage({
        tone: 'danger',
        title: 'Payment initiation failed',
        text: err.message || 'Unable to initiate payment for this order.',
      });
    } finally {
      setPayLoading(false);
    }
  };

  const handleSimulateOutcome = async (outcome) => {
    if (simOutcomeLoading || !activePayment) return;
    setSimOutcomeLoading(outcome);
    setPaymentMessage(null);
    try {
      const webhookResult = await simulateSandboxPayment(activePayment.id, outcome);
      await loadOrderAndPayments();
      setPaymentMessage({
        tone: webhookResult.payment_status === 'successful' ? 'success' : 'warning',
        title:
          webhookResult.payment_status === 'successful'
            ? 'Sandbox payment verified (Successful)'
            : 'Sandbox payment recorded as failed',
        text: webhookResult.message,
      });
    } catch (err) {
      setPaymentMessage({
        tone: 'danger',
        title: 'Sandbox webhook failed',
        text: err.message || 'Could not process sandbox payment outcome.',
      });
    } finally {
      setSimOutcomeLoading(null);
    }
  };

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

  const effectivePaymentStatus =
    paymentSummary?.effective_payment_status || order.payment_status || 'pending';
  const canPay =
    effectivePaymentStatus !== 'successful' && order.status !== 'cancelled';

  return (
    <>
      <div className={styles.toolbar}>
        <Link to="/dashboard/customer/orders">
          <Button variant="ghost" size="sm">
            <ArrowLeft size={14} aria-hidden="true" />
            Back to My Orders
          </Button>
        </Link>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <Link to={`/dashboard/customer/orders/${order.id}/track`}>
            <Button variant="primary" size="sm">
              <MapPin size={14} aria-hidden="true" />
              Track Live
            </Button>
          </Link>
          <Link to={`/dashboard/customer/support?orderId=${order.id}`}>
            <Button variant="secondary" size="sm">
              <MessageSquare size={14} aria-hidden="true" />
              Ask Support
            </Button>
          </Link>
          <Button variant="secondary" size="sm" onClick={loadOrderAndPayments}>
            <RefreshCw size={14} aria-hidden="true" />
            Refresh Status
          </Button>
        </div>
      </div>

      <Card padding="md" className={styles.orderCard}>
        <div className={styles.orderHeader}>
          <div>
            <h2 className={styles.restName}>{order.restaurant_name}</h2>
            <p className={styles.orderId}>Order ID: {order.id}</p>
          </div>
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <Badge tone={getStatusBadgeTone(order.status)}>
              Order: {formatOrderStatus(order.status)}
            </Badge>
            <Badge tone={getPaymentBadgeTone(effectivePaymentStatus)}>
              Payment: {formatOrderStatus(effectivePaymentStatus)}
            </Badge>
          </div>
        </div>

        <div className={styles.orderMetaRow}>
          <span>Delivery address: {order.delivery_address}</span>
          <span>Placed: {formatDateTime(order.created_at)}</span>
        </div>
      </Card>

      {/* Sandbox Payment Card */}
      <Card padding="md" className={styles.orderCard}>
        <div className={styles.orderHeader}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <CreditCard size={18} aria-hidden="true" />
            <h3 className={styles.restName}>Payment (Local Sandbox Flow)</h3>
          </div>
          <Badge tone={getPaymentBadgeTone(effectivePaymentStatus)}>
            {formatOrderStatus(effectivePaymentStatus)}
          </Badge>
        </div>

        <p className={styles.noteText}>
          This is a local sandbox payment flow backed by server-side HMAC-SHA256 webhook
          verification. <strong>No real money is charged.</strong> Restaurants can only
          accept/confirm orders after payment succeeds.
        </p>

        {paymentMessage && (
          <Alert tone={paymentMessage.tone} title={paymentMessage.title}>
            {paymentMessage.text}
          </Alert>
        )}

        <div className={styles.orderMetaRow}>
          <span>
            Authoritative Amount: <strong>{formatCurrency(order.total)}</strong>
          </span>
          {activePayment && (
            <span className={styles.orderId}>Pending Payment ID: {activePayment.id}</span>
          )}
        </div>

        {effectivePaymentStatus === 'successful' ? (
          <Alert tone="success" title="Order paid">
            Verified payment received. The restaurant can now accept and prepare your order.
          </Alert>
        ) : order.status === 'cancelled' ? (
          <Alert tone="warning" title="Order cancelled">
            Payments cannot be initiated for cancelled orders.
          </Alert>
        ) : canPay ? (
          <div className={styles.actionRow}>
            {!activePayment ? (
              <Button
                variant="primary"
                size="sm"
                loading={payLoading}
                disabled={payLoading}
                onClick={handleInitiatePayment}
              >
                {payLoading ? 'Initiating...' : 'Start Sandbox Payment'}
              </Button>
            ) : (
              <>
                <Button
                  variant="primary"
                  size="sm"
                  loading={simOutcomeLoading === 'succeeded'}
                  disabled={simOutcomeLoading !== null}
                  onClick={() => handleSimulateOutcome('succeeded')}
                >
                  Simulate Payment Success
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={simOutcomeLoading === 'failed'}
                  disabled={simOutcomeLoading !== null}
                  onClick={() => handleSimulateOutcome('failed')}
                >
                  Simulate Payment Failure
                </Button>
              </>
            )}
          </div>
        ) : null}

        {paymentSummary?.payments && paymentSummary.payments.length > 0 && (
          <div style={{ paddingTop: '8px', borderTop: '1px solid var(--color-border)' }}>
            <p className={styles.noteText} style={{ marginBottom: '6px' }}>
              Payment Attempts ({paymentSummary.payments.length})
            </p>
            <ul className={styles.itemBulletList}>
              {paymentSummary.payments.map((p) => (
                <li key={p.id} className={styles.itemBulletRow}>
                  <span>
                    {p.payment_provider} · {formatCurrency(p.amount)} ·{' '}
                    {formatDateTime(p.created_at)}
                  </span>
                  <Badge tone={getPaymentBadgeTone(p.payment_status)}>
                    {formatOrderStatus(p.payment_status)}
                  </Badge>
                </li>
              ))}
            </ul>
          </div>
        )}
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

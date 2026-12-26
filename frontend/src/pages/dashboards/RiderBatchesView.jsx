import { useCallback, useEffect, useState } from 'react';
import { Layers, MapPin, Play, RefreshCw } from 'lucide-react';
import {
  fetchMyBatches,
  markBatchOrderDelivered,
  markBatchOrderPickedUp,
  startBatch,
} from '../../services/batchService';
import {
  formatDateTime,
  formatOrderStatus,
  getStatusBadgeTone,
} from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './Ordering.module.css';

function getBatchBadgeTone(status) {
  switch (String(status || '').toLowerCase()) {
    case 'completed':
      return 'success';
    case 'cancelled':
      return 'danger';
    case 'pickup_in_progress':
    case 'in_transit':
      return 'info';
    default:
      return 'warning';
  }
}

export function RiderBatchesView() {
  const [batches, setBatches] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [actionMessage, setActionMessage] = useState('');
  const [busyKey, setBusyKey] = useState('');

  const loadBatches = useCallback(async () => {
    setError('');
    try {
      const data = await fetchMyBatches();
      setBatches(Array.isArray(data) ? data : []);
    } catch (err) {
      setError(err.message || 'Unable to load your delivery batches.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBatches();
  }, [loadBatches]);

  const runAction = async (key, fn, successText) => {
    if (busyKey) return;
    setBusyKey(key);
    setError('');
    setActionMessage('');
    try {
      const updated = await fn();
      setBatches((prev) => prev.map((b) => (b.id === updated.id ? updated : b)));
      setActionMessage(successText);
    } catch (err) {
      setError(err.message || 'Batch action failed.');
      await loadBatches();
    } finally {
      setBusyKey('');
    }
  };

  return (
    <>
      <div className={styles.toolbar}>
        <span className={styles.noteText}>
          Multi-order delivery batches (optional; approximate straight-line Haversine routes).
        </span>
        <Button variant="secondary" size="sm" onClick={loadBatches} disabled={loading}>
          <RefreshCw size={14} aria-hidden="true" />
          Refresh Batches
        </Button>
      </div>

      {error && (
        <Alert tone="danger" title="Batch update issue">
          {error}
        </Alert>
      )}
      {actionMessage && (
        <Alert tone="success" title="Updated">
          {actionMessage}
        </Alert>
      )}

      {loading ? (
        <Card padding="md">
          <p className={styles.restDesc}>Loading assigned batches…</p>
        </Card>
      ) : batches.length === 0 ? (
        <EmptyState
          icon={Layers}
          plannedLabel="Batches"
          title="No delivery batches assigned"
          description="When smart order batching is enabled and compatible orders are assigned together, they will appear here with ordered pickup and delivery stops."
        />
      ) : (
        <div className={styles.orderList}>
          {batches.map((batch) => (
            <Card key={batch.id} padding="md" className={styles.orderCard}>
              <div className={styles.orderHeader}>
                <div>
                  <h3 className={styles.restName}>Batch {batch.id.slice(0, 8)}</h3>
                  <p className={styles.orderId}>
                    Active orders: {batch.current_order_count}/{batch.max_capacity} · Est. route:{' '}
                    {batch.total_route_distance_km} km
                    {batch.estimated_completion_minutes != null &&
                      ` (~${batch.estimated_completion_minutes} min)`}
                  </p>
                </div>
                <Badge tone={getBatchBadgeTone(batch.batch_status)}>
                  {formatOrderStatus(batch.batch_status)}
                </Badge>
              </div>

              <p className={styles.noteText}>{batch.route_note}</p>

              {batch.batch_status === 'assigned' && (
                <div className={styles.actionRow}>
                  <Button
                    variant="primary"
                    size="sm"
                    loading={busyKey === `start-${batch.id}`}
                    disabled={Boolean(busyKey)}
                    onClick={() =>
                      runAction(
                        `start-${batch.id}`,
                        () => startBatch(batch.id),
                        'Batch pickup started.'
                      )
                    }
                  >
                    <Play size={14} aria-hidden="true" />
                    Start Batch Pickup
                  </Button>
                </div>
              )}

              <div>
                <h4 style={{ fontSize: '13.5px', fontWeight: 700, marginBottom: '8px' }}>
                  Stop Sequence (Pickup before Delivery)
                </h4>
                <ul className={styles.itemBulletList}>
                  {(batch.stops || []).map((stop) => (
                    <li
                      key={`${stop.sequence}-${stop.order_id}-${stop.stop_type}`}
                      className={styles.itemBulletRow}
                    >
                      <span>
                        <strong>#{stop.sequence}</strong> [{stop.stop_type.toUpperCase()}] {stop.label}
                        {stop.address ? ` — ${stop.address}` : ''}
                      </span>
                      <Badge tone={stop.completed ? 'success' : 'neutral'}>
                        {stop.completed ? 'Done' : 'Pending'}
                      </Badge>
                    </li>
                  ))}
                </ul>
              </div>

              <div style={{ paddingTop: '8px', borderTop: '1px solid var(--color-border)' }}>
                <h4 style={{ fontSize: '13.5px', fontWeight: 700, marginBottom: '8px' }}>
                  Orders in Batch
                </h4>
                <div className={styles.orderList}>
                  {(batch.orders || []).map((ord) => (
                    <div
                      key={ord.order_id}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: '12px',
                        flexWrap: 'wrap',
                        padding: '8px 0',
                        borderBottom: '1px solid var(--color-border)',
                      }}
                    >
                      <div>
                        <div style={{ fontSize: '13.5px', fontWeight: 600 }}>
                          {ord.restaurant_name || 'Restaurant'} ·{' '}
                          <span className={styles.orderId}>{ord.order_id.slice(0, 8)}</span>
                        </div>
                        <div className={styles.noteText}>
                          <MapPin size={11} aria-hidden="true" /> Pickup #{ord.pickup_sequence} → Drop #
                          {ord.delivery_sequence} · Assigned {formatDateTime(ord.assigned_at)}
                        </div>
                      </div>
                      <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                        <Badge tone={getStatusBadgeTone(ord.order_status)}>
                          {formatOrderStatus(ord.order_status)}
                        </Badge>
                        {ord.order_status === 'assigned' && (
                          <Button
                            variant="secondary"
                            size="sm"
                            loading={busyKey === `pu-${ord.order_id}`}
                            disabled={Boolean(busyKey)}
                            onClick={() =>
                              runAction(
                                `pu-${ord.order_id}`,
                                () => markBatchOrderPickedUp(batch.id, ord.order_id),
                                `Order ${ord.order_id.slice(0, 8)} marked picked up.`
                              )
                            }
                          >
                            Mark Picked Up
                          </Button>
                        )}
                        {(ord.order_status === 'picked_up' || ord.order_status === 'in_transit') && (
                          <Button
                            variant="primary"
                            size="sm"
                            loading={busyKey === `dl-${ord.order_id}`}
                            disabled={Boolean(busyKey)}
                            onClick={() =>
                              runAction(
                                `dl-${ord.order_id}`,
                                () => markBatchOrderDelivered(batch.id, ord.order_id),
                                `Order ${ord.order_id.slice(0, 8)} marked delivered.`
                              )
                            }
                          >
                            Mark Delivered
                          </Button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

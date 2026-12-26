import { useCallback, useEffect, useState } from 'react';
import { Clock, RefreshCw } from 'lucide-react';
import { fetchAdminSlaMetrics } from '../../services/slaService';
import { formatDateTime, formatOrderStatus } from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './Ordering.module.css';

function getSlaTone(level) {
  switch (String(level || '').toUpperCase()) {
    case 'BREACHED':
    case 'CRITICAL':
      return 'danger';
    case 'HIGH':
      return 'warning';
    case 'MEDIUM':
      return 'info';
    case 'NORMAL':
      return 'success';
    default:
      return 'neutral';
  }
}

export function AdminSlaMonitorView() {
  const [metrics, setMetrics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadMetrics = useCallback(async () => {
    setError('');
    setLoading(true);
    try {
      const data = await fetchAdminSlaMetrics();
      setMetrics(data);
    } catch (err) {
      setError(err.message || 'Unable to load SLA priority metrics.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadMetrics();
  }, [loadMetrics]);

  return (
    <>
      <div className={styles.toolbar}>
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
          <h2 style={{ fontSize: '18px', fontWeight: 700, margin: 0 }}>SLA Priority Monitor</h2>
          <Badge tone={metrics?.sla_priority_enabled ? 'success' : 'neutral'}>
            SLA Priority: {metrics?.sla_priority_enabled ? 'Enabled' : 'Disabled'}
          </Badge>
          {metrics && (
            <span className={styles.noteText}>
              Refreshed {formatDateTime(metrics.calculated_at)}
            </span>
          )}
        </div>
        <Button variant="secondary" size="sm" onClick={loadMetrics} loading={loading} disabled={loading}>
          <RefreshCw size={14} aria-hidden="true" />
          Refresh SLA
        </Button>
      </div>

      {error && (
        <Alert tone="danger" title="Failed to load SLA metrics">
          {error}
        </Alert>
      )}

      {metrics && (
        <div className={styles.grid}>
          <Card padding="sm">
            <span className={styles.noteText}>Active Eligible Orders</span>
            <div style={{ fontSize: '22px', fontWeight: 800 }}>{metrics.eligible_order_count}</div>
          </Card>
          <Card padding="sm">
            <span className={styles.noteText}>At Risk (High/Crit/Breached)</span>
            <div style={{ fontSize: '22px', fontWeight: 800 }}>{metrics.at_risk_count}</div>
          </Card>
          <Card padding="sm">
            <span className={styles.noteText}>Breached / Critical</span>
            <div style={{ fontSize: '14px', fontWeight: 700, marginTop: '6px' }}>
              {metrics.risk_counts?.BREACHED || 0} Breached · {metrics.risk_counts?.CRITICAL || 0} Critical
            </div>
          </Card>
          <Card padding="sm">
            <span className={styles.noteText}>Avg. Remaining SLA</span>
            <div style={{ fontSize: '20px', fontWeight: 700 }}>
              {metrics.avg_remaining_seconds != null
                ? `${Math.round(metrics.avg_remaining_seconds / 60)} min`
                : '—'}
            </div>
          </Card>
        </div>
      )}

      {!loading && (!metrics || (metrics.orders || []).length === 0) ? (
        <EmptyState
          icon={Clock}
          title="No active orders in SLA monitor"
          description="Eligible active orders will appear here ranked by deterministic SLA priority score."
        />
      ) : (
        <div className={styles.orderList}>
          {(metrics?.orders || []).map((ord) => (
            <Card key={ord.order_id} padding="sm" className={styles.orderCard}>
              <div className={styles.orderHeader}>
                <div>
                  <div style={{ fontSize: '14px', fontWeight: 700 }}>
                    Order <span className={styles.orderId}>{String(ord.order_id).slice(0, 8)}</span>
                  </div>
                  <p className={styles.noteText}>
                    Status: {formatOrderStatus(ord.order_status)} ({ord.external_status}) · Dispatch:{' '}
                    {formatOrderStatus(ord.dispatch_state)}
                    {ord.is_batched ? ' (Batched)' : ''}
                  </p>
                </div>
                <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                  <Badge tone={getSlaTone(ord.sla_risk_level)}>{ord.sla_risk_level}</Badge>
                  <Badge tone="neutral">Score {ord.priority_score}</Badge>
                </div>
              </div>
              <div className={styles.orderMetaRow}>
                <span>Deadline: {formatDateTime(ord.sla_deadline)}</span>
                <span>
                  {ord.overdue_seconds > 0
                    ? `Overdue: ${Math.ceil(ord.overdue_seconds / 60)} min`
                    : ord.remaining_seconds != null
                      ? `Remaining: ${Math.ceil(ord.remaining_seconds / 60)} min`
                      : 'Deadline unknown'}
                </span>
                <span>Surge: {ord.surge_level}</span>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

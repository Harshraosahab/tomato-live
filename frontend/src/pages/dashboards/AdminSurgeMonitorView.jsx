import { useCallback, useEffect, useState } from 'react';
import { Activity, RefreshCw } from 'lucide-react';
import { fetchAdminSurgeMetrics } from '../../services/surgeService';
import { formatDateTime } from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './Ordering.module.css';

function getSurgeBadgeTone(level) {
  switch (String(level || '').toUpperCase()) {
    case 'CRITICAL':
      return 'danger';
    case 'HIGH':
      return 'warning';
    case 'MEDIUM':
      return 'info';
    case 'NORMAL':
      return 'success';
    case 'INSUFFICIENT_DATA':
    default:
      return 'neutral';
  }
}

export function AdminSurgeMonitorView() {
  const [metrics, setMetrics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');

  const loadMetrics = useCallback(async (forceRefresh = false) => {
    setError('');
    if (forceRefresh) setRefreshing(true);
    else setLoading(true);
    try {
      const data = await fetchAdminSurgeMetrics({ refresh: forceRefresh });
      setMetrics(data);
    } catch (err) {
      setError(err.message || 'Unable to load surge-aware dispatch metrics.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadMetrics(false);
  }, [loadMetrics]);

  if (loading && !metrics) {
    return (
      <Card padding="md">
        <p className={styles.restDesc}>Loading surge-aware dispatch metrics…</p>
      </Card>
    );
  }

  return (
    <>
      <div className={styles.toolbar}>
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
          <Badge tone={metrics?.surge_dispatch_enabled ? 'success' : 'neutral'}>
            Surge Dispatch: {metrics?.surge_dispatch_enabled ? 'Enabled' : 'Disabled'}
          </Badge>
          <Badge tone={metrics?.batching_enabled ? 'info' : 'neutral'}>
            Batching: {metrics?.batching_enabled ? 'Enabled' : 'Disabled'}
          </Badge>
          {metrics && (
            <span className={styles.noteText}>
              {metrics.cached ? 'Cached' : 'Fresh'} · Calculated {formatDateTime(metrics.calculated_at)}
            </span>
          )}
        </div>
        <Button
          variant="secondary"
          size="sm"
          loading={refreshing}
          disabled={refreshing}
          onClick={() => loadMetrics(true)}
        >
          <RefreshCw size={14} aria-hidden="true" />
          Refresh Zones
        </Button>
      </div>

      <Alert tone="info" title="Priority optimization only (no surge pricing)">
        {metrics?.pricing_note ||
          'Surge-aware dispatch adjusts rider assignment priority only; customer order prices are never modified.'}
      </Alert>

      {error && (
        <Alert tone="danger" title="Failed to load surge metrics">
          {error}
        </Alert>
      )}

      {metrics && (
        <div className={styles.grid}>
          <Card padding="sm">
            <span className={styles.noteText}>Active Zones</span>
            <div style={{ fontSize: '24px', fontWeight: 800 }}>{metrics.total_zones}</div>
          </Card>
          <Card padding="sm">
            <span className={styles.noteText}>Eligible Demand</span>
            <div style={{ fontSize: '24px', fontWeight: 800 }}>{metrics.total_eligible_demand}</div>
          </Card>
          <Card padding="sm">
            <span className={styles.noteText}>Available Riders</span>
            <div style={{ fontSize: '24px', fontWeight: 800 }}>{metrics.total_available_supply}</div>
          </Card>
          <Card padding="sm">
            <span className={styles.noteText}>Highest Surge Level</span>
            <div style={{ marginTop: '6px' }}>
              <Badge tone={getSurgeBadgeTone(metrics.highest_surge_level)}>
                {metrics.highest_surge_level}
              </Badge>
            </div>
          </Card>
        </div>
      )}

      {!metrics || (metrics.zones || []).length === 0 ? (
        <EmptyState
          icon={Activity}
          title="No active demand zones right now"
          description="Real surge zones appear automatically when eligible paid orders are awaiting dispatch."
        />
      ) : (
        <div className={styles.orderList}>
          {metrics.zones.map((zone) => (
            <Card key={zone.zone_id} padding="md" className={styles.orderCard}>
              <div className={styles.orderHeader}>
                <div>
                  <h3 className={styles.restName}>{zone.zone_id}</h3>
                  <p className={styles.orderId}>
                    Center ~({zone.center_lat}, {zone.center_lng}) · Radius {zone.radius_km} km
                  </p>
                </div>
                <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                  <Badge tone={getSurgeBadgeTone(zone.surge_level)}>
                    {zone.surge_level}
                  </Badge>
                  <Badge tone="neutral">×{zone.priority_multiplier}</Badge>
                </div>
              </div>

              <div className={styles.orderMetaRow}>
                <span>
                  Demand: <strong>{zone.demand_count}</strong>
                </span>
                <span>
                  Available riders: <strong>{zone.available_supply_count}</strong>
                </span>
                <span>Busy/full: {zone.busy_supply_count}</span>
                <span>
                  Ratio:{' '}
                  <strong>
                    {zone.zero_supply
                      ? '∞ (0 supply)'
                      : zone.demand_to_supply_ratio != null
                        ? zone.demand_to_supply_ratio
                        : '—'}
                  </strong>
                </span>
                <span>Data: {zone.data_fresh ? 'Fresh' : 'Stale/No Redis'}</span>
              </div>
              <p className={styles.noteText}>{zone.explanation}</p>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

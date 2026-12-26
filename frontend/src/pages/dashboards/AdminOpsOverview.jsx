import { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import apiClient from '../../services/apiClient';
import { API_ORIGIN } from '../../utils/constants';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import styles from './Ordering.module.css';

export function AdminOpsOverview() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const resp = await apiClient.get(`${API_ORIGIN}/api/admin/overview`);
      setData(resp.data);
    } catch (err) {
      setError(err.message || 'Unable to load platform operations overview.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  return (
    <>
      <div className={styles.toolbar}>
        <h2 style={{ fontSize: '18px', fontWeight: 700, margin: 0 }}>Platform Operations</h2>
        <Button variant="secondary" size="sm" onClick={loadOverview} loading={loading} disabled={loading}>
          <RefreshCw size={14} aria-hidden="true" />
          Refresh Overview
        </Button>
      </div>

      {error && (
        <Alert tone="danger" title="Overview unavailable">
          {error}
        </Alert>
      )}

      {data && (
        <>
          <div className={styles.grid}>
            <Card padding="sm">
              <span className={styles.noteText}>Users (Total)</span>
              <div style={{ fontSize: '22px', fontWeight: 800 }}>{data.users?.total ?? 0}</div>
              <p className={styles.noteText}>
                C: {data.users?.by_role?.customer || 0} · Rest: {data.users?.by_role?.restaurant || 0} ·
                R: {data.users?.by_role?.rider || 0} · A: {data.users?.by_role?.admin || 0}
              </p>
            </Card>
            <Card padding="sm">
              <span className={styles.noteText}>Restaurants</span>
              <div style={{ fontSize: '22px', fontWeight: 800 }}>{data.restaurants?.total ?? 0}</div>
              <p className={styles.noteText}>Open: {data.restaurants?.open ?? 0}</p>
            </Card>
            <Card padding="sm">
              <span className={styles.noteText}>Orders</span>
              <div style={{ fontSize: '22px', fontWeight: 800 }}>{data.orders?.total ?? 0}</div>
              <p className={styles.noteText}>
                Delivered: {data.orders?.by_status?.delivered || 0} · Cancelled:{' '}
                {data.orders?.by_status?.cancelled || 0}
              </p>
            </Card>
            <Card padding="sm">
              <span className={styles.noteText}>Payments</span>
              <div style={{ fontSize: '22px', fontWeight: 800 }}>{data.payments?.total ?? 0}</div>
              <p className={styles.noteText}>
                Successful: {data.payments?.by_status?.successful || 0} · Failed:{' '}
                {data.payments?.by_status?.failed || 0} · Pending:{' '}
                {data.payments?.by_status?.pending || 0}
              </p>
            </Card>
            <Card padding="sm">
              <span className={styles.noteText}>Riders</span>
              <div style={{ fontSize: '22px', fontWeight: 800 }}>{data.riders?.total ?? 0}</div>
              <p className={styles.noteText}>
                Avail: {data.riders?.by_availability?.available || 0} · Busy:{' '}
                {data.riders?.by_availability?.busy || 0} · Off:{' '}
                {data.riders?.by_availability?.offline || 0}
              </p>
            </Card>
            <Card padding="sm">
              <span className={styles.noteText}>Dispatch Queue</span>
              <div style={{ fontSize: '22px', fontWeight: 800 }}>
                {data.dispatch?.pending_offers ?? 0}
              </div>
              <p className={styles.noteText}>
                Pending offers · Active batches: {data.dispatch?.active_batches ?? 0}
              </p>
            </Card>
          </div>

          <Card padding="sm">
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
              <span className={styles.noteText} style={{ fontWeight: 600 }}>Feature Flags:</span>
              <Badge tone={data.features?.batching_enabled ? 'success' : 'neutral'}>
                Batching: {data.features?.batching_enabled ? 'ON' : 'OFF'}
              </Badge>
              <Badge tone={data.features?.surge_dispatch_enabled ? 'success' : 'neutral'}>
                Surge: {data.features?.surge_dispatch_enabled ? 'ON' : 'OFF'}
              </Badge>
              <Badge tone={data.features?.sla_priority_enabled ? 'success' : 'neutral'}>
                SLA: {data.features?.sla_priority_enabled ? 'ON' : 'OFF'}
              </Badge>
              <Badge tone={data.features?.rate_limit_enabled ? 'success' : 'neutral'}>
                Rate Limit: {data.features?.rate_limit_enabled ? 'ON' : 'OFF'}
              </Badge>
              <Badge tone={data.features?.eval_actors_enabled ? 'warning' : 'neutral'}>
                Eval Actors: {data.features?.eval_actors_enabled ? 'ON' : 'OFF'}
              </Badge>
            </div>
          </Card>
        </>
      )}
    </>
  );
}

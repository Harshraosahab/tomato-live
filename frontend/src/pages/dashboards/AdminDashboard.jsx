import {
  Activity,
  BarChart3,
  LayoutDashboard,
  RefreshCw,
  Shield,
  Users,
} from 'lucide-react';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import { useBackendStatus } from '../../hooks/useBackendStatus';
import { AdminSurgeMonitorView } from './AdminSurgeMonitorView';
import { AdminSlaMonitorView } from './AdminSlaMonitorView';
import styles from './DashboardContent.module.css';

const NAV_ITEMS = [
  { label: 'Overview', to: '/dashboard/admin', icon: LayoutDashboard, end: true },
  { label: 'System Health', to: '/dashboard/admin/health', icon: Activity },
  { label: 'Users & Roles', to: '/dashboard/admin/users', icon: Users },
  { label: 'Dispatch Monitor', to: '/dashboard/admin/dispatch', icon: Shield },
  { label: 'Analytics', to: '/dashboard/admin/analytics', icon: BarChart3 },
];

const SECTIONS = {
  overview: {
    title: 'Admin Console',
    subtitle: 'Operational readiness, service health, and future platform controls.',
    icon: Shield,
    emptyTitle: 'Platform management modules pending',
    emptyDescription:
      'User moderation, SLA monitoring, rate limiting controls, and analytics charts will be built in upcoming parts. Live infrastructure health above reflects real backend probes.',
  },
  health: {
    title: 'System Health & Readiness',
    subtitle: 'Live probe results from /api/v1/health and /api/v1/health/ready.',
    icon: Activity,
  },
  users: {
    title: 'Users & Roles',
    subtitle: 'Directory and RBAC administration across all actor types.',
    icon: Users,
    emptyTitle: 'User directory not available yet',
    emptyDescription:
      'User registration, JWT authentication, and admin role management will be added in future parts.',
  },
  dispatch: {
    title: 'Dispatch & Surge Monitor',
    subtitle: 'Live demand-vs-supply zones, surge priority multipliers, and batching status.',
    icon: Shield,
  },
  analytics: {
    title: 'Operations Analytics',
    subtitle: 'Delivery performance and throughput charts powered by Recharts.',
    icon: BarChart3,
    emptyTitle: 'Analytics pipeline not built yet',
    emptyDescription:
      'Recharts is installed and ready for future real-data metrics. No fabricated charts or KPIs are rendered in Part 1.',
  },
};

function statusTone(depStatus) {
  if (depStatus === 'up') return 'success';
  if (depStatus === 'down') return 'danger';
  return 'neutral';
}

export function AdminDashboard({ section = 'overview' }) {
  const view = SECTIONS[section] || SECTIONS.overview;
  const { connection, liveness, readiness, error, lastChecked, refresh } =
    useBackendStatus();

  const pg = readiness?.dependencies?.postgresql;
  const redis = readiness?.dependencies?.redis;
  const showLiveHealth = section === 'overview' || section === 'health';

  return (
    <DashboardLayout
      roleLabel="Admin"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={NAV_ITEMS}
    >
      <Alert tone="info" title="Admin analytics modules pending (Part 4+)">
        Your admin session is authenticated. Infrastructure health cards below report live
        backend readiness; analytics and moderation modules arrive in upcoming parts.
      </Alert>

      {showLiveHealth && (
        <>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <span style={{ fontSize: 13, color: 'var(--color-text-secondary)' }}>
              {lastChecked
                ? `Last checked at ${new Date(lastChecked).toLocaleTimeString()}`
                : 'Running initial health check...'}
            </span>
            <Button variant="secondary" size="sm" onClick={refresh}>
              <RefreshCw size={14} />
              Re-check Readiness
            </Button>
          </div>

          <div className={styles.statusGrid}>
            <Card padding="sm" className={styles.statusBox}>
              <div className={styles.statusBoxHead}>
                <span>FastAPI Process</span>
                <Badge
                  tone={
                    connection === 'connected' || connection === 'degraded'
                      ? 'success'
                      : connection === 'checking'
                      ? 'neutral'
                      : 'danger'
                  }
                >
                  {liveness?.status === 'alive'
                    ? 'Alive'
                    : connection === 'checking'
                    ? 'Checking'
                    : 'Offline'}
                </Badge>
              </div>
              <p className={styles.statusBoxDetail}>
                {liveness
                  ? `Service: ${liveness.service} v${liveness.version}`
                  : error || 'Unable to reach /api/v1/health'}
              </p>
            </Card>

            <Card padding="sm" className={styles.statusBox}>
              <div className={styles.statusBoxHead}>
                <span>PostgreSQL</span>
                <Badge tone={statusTone(pg?.status)}>
                  {pg ? (pg.status === 'up' ? 'Connected' : 'Down') : 'Unknown'}
                </Badge>
              </div>
              <p className={styles.statusBoxDetail}>
                {pg
                  ? `${pg.message} (${pg.latency_ms} ms)`
                  : 'Waiting for readiness response.'}
              </p>
            </Card>

            <Card padding="sm" className={styles.statusBox}>
              <div className={styles.statusBoxHead}>
                <span>Redis</span>
                <Badge tone={statusTone(redis?.status)}>
                  {redis ? (redis.status === 'up' ? 'Connected' : 'Down') : 'Unknown'}
                </Badge>
              </div>
              <p className={styles.statusBoxDetail}>
                {redis
                  ? `${redis.message} (${redis.latency_ms} ms)`
                  : 'Waiting for readiness response.'}
              </p>
            </Card>
          </div>
        </>
      )}

      {section === 'dispatch' && (
        <>
          <AdminSurgeMonitorView />
          <div style={{ marginTop: 20 }}>
            <AdminSlaMonitorView />
          </div>
        </>
      )}

      {view.emptyTitle && (
        <EmptyState
          icon={view.icon}
          title={view.emptyTitle}
          description={view.emptyDescription}
        />
      )}
    </DashboardLayout>
  );
}

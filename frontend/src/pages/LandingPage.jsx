import { Link } from 'react-router-dom';
import {
  ArrowRight,
  CheckCircle2,
  Database,
  Layers,
  MapPin,
  Radio,
  RefreshCw,
  Server,
  ShieldCheck,
  Store,
  UtensilsCrossed,
  Bike,
  Activity,
} from 'lucide-react';
import { useBackendStatus } from '../hooks/useBackendStatus';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { Badge } from '../components/ui/Badge';
import { Alert } from '../components/ui/Alert';
import { API_BASE_URL } from '../utils/constants';
import styles from './LandingPage.module.css';

const FEATURES = [
  {
    icon: Server,
    title: 'Order Management & State Machine',
    description:
      'Idempotent order creation with server-calculated totals, strict lifecycle transitions, and full OrderStatusHistory audit logs.',
  },
  {
    icon: ShieldCheck,
    title: 'Signed Payment Verification',
    description:
      'HMAC-SHA256 webhook verification with replay protection, timestamp validation, and mandatory payment gating before kitchen acceptance.',
  },
  {
    icon: Radio,
    title: 'Asynchronous Dispatch Engine',
    description:
      'PostgreSQL transactional outbox feeding a Redis Streams worker with 30-second rider offers, retries, dead-letter handling, and row-locked assignment.',
  },
  {
    icon: MapPin,
    title: 'Live Tracking & Approximate ETA',
    description:
      'Redis GEO rider tracking with 60-second staleness detection, authenticated Server-Sent Events with replay, and Leaflet map visualization.',
  },
  {
    icon: Database,
    title: 'AI Customer Support',
    description:
      'Role-scoped support assistant using allowlisted backend tools for order, payment, dispatch, and delay analysis with a deterministic fallback.',
  },
  {
    icon: Layers,
    title: 'Smart Dispatch & Rate Limiting',
    description:
      'Optional multi-order batching, surge-aware priority scoring, SLA risk monitoring, and atomic Redis Lua API rate limiting.',
  },
];

const HOW_IT_WORKS = [
  {
    step: '01',
    icon: UtensilsCrossed,
    title: 'Customer Places & Pays',
    description:
      'Customers browse open restaurants, submit idempotent orders, and verify payment through the signed webhook flow.',
  },
  {
    step: '02',
    icon: Store,
    title: 'Restaurant Prepares',
    description:
      'Kitchen staff confirm paid orders, track preparation milestones, and mark orders ready to publish an atomic dispatch event.',
  },
  {
    step: '03',
    icon: Bike,
    title: 'Rider Dispatch & Tracking',
    description:
      'The background worker matches nearby active riders, manages 30-second offers, and streams live GPS and ETA updates over SSE.',
  },
  {
    step: '04',
    icon: Activity,
    title: 'Operations Monitoring',
    description:
      'Admins monitor service readiness, live platform counts, demand-vs-supply surge zones, and order SLA risk in real time.',
  },
];

function formatDepTone(status) {
  if (status === 'up') return 'success';
  if (status === 'down') return 'danger';
  return 'neutral';
}

export function LandingPage() {
  const { connection, liveness, readiness, error, lastChecked, refresh } =
    useBackendStatus();

  const pg = readiness?.dependencies?.postgresql;
  const redis = readiness?.dependencies?.redis;

  return (
    <div className={styles.page}>
      {/* Hero */}
      <section className={styles.hero}>
        <div className={`container ${styles.heroInner}`}>
          <div className={styles.heroCopy}>
            <Badge tone="brand">Order Dispatch &amp; Live Tracking</Badge>
            <h1 className={styles.heroTitle}>
              Real-time order dispatch, tracking, and delivery operations.
            </h1>
            <p className={styles.heroSubtitle}>
              Tomato Live coordinates customers, restaurants, riders, and operations teams
              using React 19, FastAPI, PostgreSQL, and Redis Streams.
            </p>

            <div className={styles.heroActions}>
              <Link to="/dashboard/customer">
                <Button variant="primary" size="lg">
                  Explore Customer Portal
                  <ArrowRight size={17} />
                </Button>
              </Link>
              <Link to="/dashboard/restaurant">
                <Button variant="secondary" size="lg">
                  Restaurant Dashboard
                </Button>
              </Link>
            </div>

            <div className={styles.heroLinks}>
              <Link to="/dashboard/rider" className={styles.inlineLink}>
                Rider workspace →
              </Link>
              <Link to="/dashboard/admin" className={styles.inlineLink}>
                Admin console →
              </Link>
            </div>
          </div>

          <Card className={styles.statusCard} padding="md">
            <div className={styles.statusCardHeader}>
              <div>
                <p className={styles.statusCardEyebrow}>Live Connection Check</p>
                <h2 className={styles.statusCardTitle}>Backend Infrastructure</h2>
              </div>
              <button
                type="button"
                onClick={refresh}
                className={styles.refreshBtn}
                title="Refresh backend status"
              >
                <RefreshCw
                  size={15}
                  className={connection === 'checking' ? styles.spinning : ''}
                />
                <span>Refresh</span>
              </button>
            </div>

            <div className={styles.statusRows}>
              <div className={styles.statusRow}>
                <span>FastAPI Server</span>
                <Badge
                  tone={
                    connection === 'connected' || connection === 'degraded'
                      ? 'success'
                      : connection === 'checking'
                      ? 'neutral'
                      : 'danger'
                  }
                >
                  {connection === 'checking'
                    ? 'Checking...'
                    : liveness?.status === 'alive'
                    ? 'Alive'
                    : 'Offline'}
                </Badge>
              </div>

              <div className={styles.statusRow}>
                <span>PostgreSQL</span>
                <Badge tone={formatDepTone(pg?.status)}>
                  {pg ? (pg.status === 'up' ? `Up (${pg.latency_ms} ms)` : 'Unavailable') : 'Unknown'}
                </Badge>
              </div>

              <div className={styles.statusRow}>
                <span>Redis</span>
                <Badge tone={formatDepTone(redis?.status)}>
                  {redis
                    ? redis.status === 'up'
                      ? `Up (${redis.latency_ms} ms)`
                      : 'Unavailable'
                    : 'Unknown'}
                </Badge>
              </div>
            </div>

            {error && (
              <Alert
                tone={connection === 'offline' ? 'danger' : 'warning'}
                className={styles.statusAlert}
              >
                {error}
              </Alert>
            )}

            {connection === 'connected' && (
              <Alert tone="success" className={styles.statusAlert}>
                API server, PostgreSQL, and Redis passed real connectivity checks.
              </Alert>
            )}

            <div className={styles.statusFooter}>
              <code className={styles.endpointCode}>{API_BASE_URL}</code>
              <span>
                {lastChecked
                  ? `Checked ${new Date(lastChecked).toLocaleTimeString()}`
                  : 'Waiting for response'}
              </span>
            </div>
          </Card>
        </div>
      </section>

      {/* Features */}
      <section id="features" className={styles.section}>
        <div className="container">
          <div className={styles.sectionHeader}>
            <Badge tone="neutral">Core Capabilities</Badge>
            <h2 className={styles.sectionTitle}>Built for reliable delivery workflows</h2>
            <p className={styles.sectionSubtitle}>
              End-to-end backend services and role-specific workspaces designed around
              transactional integrity, concurrency safety, and real-time visibility.
            </p>
          </div>

          <div className={styles.featuresGrid}>
            {FEATURES.map(({ icon: Icon, title, description }) => (
              <Card key={title} className={styles.featureCard} padding="md">
                <div className={styles.featureIcon}>
                  <Icon size={20} strokeWidth={1.9} aria-hidden="true" />
                </div>
                <h3 className={styles.featureTitle}>{title}</h3>
                <p className={styles.featureDescription}>{description}</p>
              </Card>
            ))}
          </div>
        </div>
      </section>

      {/* How it works */}
      <section id="how-it-works" className={`${styles.section} ${styles.sectionMuted}`}>
        <div className="container">
          <div className={styles.sectionHeader}>
            <Badge tone="neutral">Order Lifecycle</Badge>
            <h2 className={styles.sectionTitle}>How Tomato Live works</h2>
            <p className={styles.sectionSubtitle}>
              From order placement and payment verification through background dispatch,
              live SSE tracking, and delivery confirmation.
            </p>
          </div>

          <div className={styles.stepsGrid}>
            {HOW_IT_WORKS.map(({ step, icon: Icon, title, description }) => (
              <Card key={step} className={styles.stepCard} padding="md">
                <div className={styles.stepTop}>
                  <span className={styles.stepNumber}>{step}</span>
                  <Icon size={20} className={styles.stepIcon} aria-hidden="true" />
                </div>
                <h3 className={styles.stepTitle}>{title}</h3>
                <p className={styles.stepDescription}>{description}</p>
              </Card>
            ))}
          </div>
        </div>
      </section>

      {/* System Status Details */}
      <section id="system-status" className={styles.section}>
        <div className="container">
          <Card padding="lg" className={styles.ctaCard}>
            <div className={styles.ctaText}>
              <h2 className={styles.ctaTitle}>Sign in to a role workspace</h2>
              <p className={styles.ctaDescription}>
                Access Customer ordering, Restaurant fulfillment, Rider dispatch, or Admin
                operations using live PostgreSQL and Redis state.
              </p>
              <ul className={styles.ctaList}>
                <li>
                  <CheckCircle2 size={16} /> JWT authentication with role-based access control
                </li>
                <li>
                  <CheckCircle2 size={16} /> Live health probes to FastAPI, PostgreSQL, and Redis
                </li>
                <li>
                  <CheckCircle2 size={16} /> Responsive desktop, tablet, and mobile layouts
                </li>
              </ul>
            </div>
            <div className={styles.ctaButtons}>
              <Link to="/register">
                <Button variant="primary" size="lg" fullWidth>
                  Create Account
                </Button>
              </Link>
              <Link to="/login">
                <Button variant="secondary" size="lg" fullWidth>
                  Sign In
                </Button>
              </Link>
            </div>
          </Card>
        </div>
      </section>
    </div>
  );
}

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
    title: 'Modular FastAPI Backend',
    description:
      'Versioned /api/v1 endpoints with centralized configuration, dependency injection, structured JSON logging, and safe error envelopes.',
  },
  {
    icon: Database,
    title: 'PostgreSQL & Alembic Ready',
    description:
      'SQLAlchemy 2.0 pooled engine configuration and Alembic migration scaffolding prepared for upcoming domain schemas.',
  },
  {
    icon: Radio,
    title: 'Redis Readiness Layer',
    description:
      'Centralized Redis client lifecycle with real PING verification, ready for future geo-dispatch queues and caching.',
  },
  {
    icon: MapPin,
    title: 'Map & Tracking Prepared',
    description:
      'Leaflet and OpenStreetMap dependencies installed so live rider tracking can be introduced cleanly in later phases.',
  },
  {
    icon: ShieldCheck,
    title: 'Consistent Error Handling',
    description:
      'Centralized exception handlers return predictable JSON envelopes without exposing internal stack traces or secrets.',
  },
  {
    icon: Layers,
    title: 'Role-Based Dashboard Shells',
    description:
      'Dedicated responsive workspaces for Customers, Restaurants, Riders, and Admins with honest empty states.',
  },
];

const HOW_IT_WORKS = [
  {
    step: '01',
    icon: UtensilsCrossed,
    title: 'Customer Places Order',
    description:
      'Order intake, validation, and idempotent payment verification will connect customers directly to kitchens.',
  },
  {
    step: '02',
    icon: Store,
    title: 'Restaurant Prepares',
    description:
      'Kitchen dashboards will accept incoming orders, track preparation milestones, and trigger pickup readiness.',
  },
  {
    step: '03',
    icon: Bike,
    title: 'Rider Dispatch & Tracking',
    description:
      'Background dispatch queues and live location streams will assign nearby riders and broadcast real-time ETAs.',
  },
  {
    step: '04',
    icon: Activity,
    title: 'Admin Monitoring',
    description:
      'Operations teams will monitor system readiness, delivery SLAs, and service health from one unified console.',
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
            <Badge tone="brand">Part 1 · Full-Stack Foundation</Badge>
            <h1 className={styles.heroTitle}>
              Reliable order dispatch and live tracking, built from the ground up.
            </h1>
            <p className={styles.heroSubtitle}>
              Tomato Live is the full-stack platform foundation for coordinating customers,
              restaurants, riders, and operations teams using React 19, FastAPI,
              PostgreSQL, and Redis.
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
            <Badge tone="neutral">Architecture Foundation</Badge>
            <h2 className={styles.sectionTitle}>What is implemented in Part 1</h2>
            <p className={styles.sectionSubtitle}>
              A clean, maintainable full-stack scaffold ready for authentication, order
              state machines, payments, and live dispatch in subsequent parts.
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
            <Badge tone="neutral">Target Delivery Lifecycle</Badge>
            <h2 className={styles.sectionTitle}>How Tomato Live will work</h2>
            <p className={styles.sectionSubtitle}>
              Planned end-to-end delivery flow across all four role workspaces (business
              logic will be introduced in upcoming parts).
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
              <h2 className={styles.ctaTitle}>Start exploring the workspace shells</h2>
              <p className={styles.ctaDescription}>
                Preview the login, registration, and role-specific dashboard interfaces.
                No mock orders, fake riders, or synthetic analytics are displayed.
              </p>
              <ul className={styles.ctaList}>
                <li>
                  <CheckCircle2 size={16} /> Honest empty states for upcoming modules
                </li>
                <li>
                  <CheckCircle2 size={16} /> Live Axios health checks to FastAPI
                </li>
                <li>
                  <CheckCircle2 size={16} /> Responsive desktop, tablet, and mobile layout
                </li>
              </ul>
            </div>
            <div className={styles.ctaButtons}>
              <Link to="/register">
                <Button variant="primary" size="lg" fullWidth>
                  Create Account UI
                </Button>
              </Link>
              <Link to="/login">
                <Button variant="secondary" size="lg" fullWidth>
                  Open Login UI
                </Button>
              </Link>
            </div>
          </Card>
        </div>
      </section>
    </div>
  );
}

import {
  Bike,
  CheckCircle2,
  LayoutDashboard,
  Map,
  Navigation,
} from 'lucide-react';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './DashboardContent.module.css';

const NAV_ITEMS = [
  { label: 'Overview', to: '/dashboard/rider', icon: LayoutDashboard, end: true },
  { label: 'Dispatch Offers', to: '/dashboard/rider/offers', icon: Bike },
  { label: 'Active Route', to: '/dashboard/rider/route', icon: Map },
  { label: 'Location Updates', to: '/dashboard/rider/location', icon: Navigation },
  { label: 'Completed Drops', to: '/dashboard/rider/history', icon: CheckCircle2 },
];

const SECTIONS = {
  overview: {
    title: 'Rider Dashboard',
    subtitle: 'Availability status, dispatch assignments, and live route sharing.',
    icon: Bike,
    emptyTitle: 'Rider dispatch is not active yet',
    emptyDescription:
      'Redis GEO indexing, background dispatch queues, atomic assignment locking, and live location updates will power this workspace in later parts.',
  },
  offers: {
    title: 'Dispatch Offers',
    subtitle: 'Accept or decline assigned pickup and delivery jobs.',
    icon: Bike,
    emptyTitle: 'No dispatch assignments',
    emptyDescription:
      'Rider assignment and concurrency-safe locking are out of scope for Part 1.',
  },
  route: {
    title: 'Active Route',
    subtitle: 'Turn-by-turn delivery view built with Leaflet and OpenStreetMap.',
    icon: Map,
    emptyTitle: 'Route map not connected yet',
    emptyDescription:
      'Leaflet is prepared in package.json for future live map rendering without placeholder coordinates.',
  },
  location: {
    title: 'Location Updates',
    subtitle: 'Stream periodic GPS coordinates to Redis GEO.',
    icon: Navigation,
    emptyTitle: 'Telemetry ingestion disabled',
    emptyDescription:
      'Rider coordinate ingestion and WebSocket broadcasting will be implemented in a later part.',
  },
  history: {
    title: 'Completed Deliveries',
    subtitle: 'Archive of completed drop-offs and handoff timestamps.',
    icon: CheckCircle2,
    emptyTitle: 'No completed deliveries',
    emptyDescription:
      'Historical delivery logs will populate once order fulfillment workflows are built.',
  },
};

export function RiderDashboard({ section = 'overview' }) {
  const view = SECTIONS[section] || SECTIONS.overview;

  return (
    <DashboardLayout
      roleLabel="Rider"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={NAV_ITEMS}
    >
      <Alert tone="info" title="Rider dispatch modules pending (Part 4+)">
        Your rider session is authenticated. Redis GEO presence, telemetry, and dispatch
        assignment logic will be connected in upcoming parts.
      </Alert>

      <EmptyState
        icon={view.icon}
        title={view.emptyTitle}
        description={view.emptyDescription}
      />

      {section === 'overview' && (
        <div className={styles.introGrid}>
          <Card padding="sm" className={styles.moduleCard}>
            <span className={styles.moduleLabel}>Upcoming Module</span>
            <h3 className={styles.moduleTitle}>Redis GEO Presence</h3>
            <p className={styles.moduleNote}>
              Index active rider coordinates for fast nearby-rider lookups.
            </p>
          </Card>
          <Card padding="sm" className={styles.moduleCard}>
            <span className={styles.moduleLabel}>Upcoming Module</span>
            <h3 className={styles.moduleTitle}>Safe Assignment Locks</h3>
            <p className={styles.moduleNote}>
              Prevent double-assignment under concurrent dispatch attempts.
            </p>
          </Card>
          <Card padding="sm" className={styles.moduleCard}>
            <span className={styles.moduleLabel}>Upcoming Module</span>
            <h3 className={styles.moduleTitle}>Smart Batching</h3>
            <p className={styles.moduleNote}>
              Planned support for route-aware batching and SLA priority dispatch.
            </p>
          </Card>
        </div>
      )}
    </DashboardLayout>
  );
}

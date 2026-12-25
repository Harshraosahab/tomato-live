import {
  Clock,
  Compass,
  CreditCard,
  LayoutDashboard,
  MapPin,
  ShoppingBag,
} from 'lucide-react';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './DashboardContent.module.css';

const NAV_ITEMS = [
  { label: 'Overview', to: '/dashboard/customer', icon: LayoutDashboard, end: true },
  { label: 'Browse Restaurants', to: '/dashboard/customer/restaurants', icon: Compass },
  { label: 'My Orders', to: '/dashboard/customer/orders', icon: ShoppingBag },
  { label: 'Live Tracking', to: '/dashboard/customer/tracking', icon: MapPin },
  { label: 'Payment History', to: '/dashboard/customer/payments', icon: CreditCard },
];

const SECTIONS = {
  overview: {
    title: 'Customer Dashboard',
    subtitle: 'Order discovery, checkout, and real-time delivery tracking workspace.',
    icon: ShoppingBag,
    emptyTitle: 'No active orders yet',
    emptyDescription:
      'Restaurant discovery, cart checkout, payment verification, and live order tracking will appear here once backend ordering modules are implemented.',
  },
  restaurants: {
    title: 'Browse Restaurants',
    subtitle: 'Partner kitchens and menus near your delivery location.',
    icon: Compass,
    emptyTitle: 'Restaurant catalog not connected',
    emptyDescription:
      'Menu browsing and restaurant availability filters will be powered by PostgreSQL catalog endpoints in an upcoming part.',
  },
  orders: {
    title: 'My Orders',
    subtitle: 'Track ongoing and historical orders across state transitions.',
    icon: Clock,
    emptyTitle: 'Order history is empty',
    emptyDescription:
      'Order creation and the order state machine have not been implemented yet. No placeholder orders are shown here.',
  },
  tracking: {
    title: 'Live Order Tracking',
    subtitle: 'Real-time rider location and ETA updates via OpenStreetMap.',
    icon: MapPin,
    emptyTitle: 'Live tracking is not active yet',
    emptyDescription:
      'Leaflet and OpenStreetMap are installed and prepared for upcoming WebSocket/SSE rider tracking and ETA calculation.',
  },
  payments: {
    title: 'Payment History',
    subtitle: 'Verified payment records and transaction statuses.',
    icon: CreditCard,
    emptyTitle: 'No payment transactions available',
    emptyDescription:
      'Payment processing and signed webhook verification are reserved for a later part of Tomato Live.',
  },
};

export function CustomerDashboard({ section = 'overview' }) {
  const view = SECTIONS[section] || SECTIONS.overview;

  return (
    <DashboardLayout
      roleLabel="Customer"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={NAV_ITEMS}
    >
      <Alert tone="info" title="Preview shell only (Part 1)">
        Authentication and ordering APIs are not implemented yet. This workspace displays
        honest empty states without mock orders or payment records.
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
            <h3 className={styles.moduleTitle}>Order Creation</h3>
            <p className={styles.moduleNote}>
              Validated checkout flow backed by PostgreSQL transactions.
            </p>
          </Card>
          <Card padding="sm" className={styles.moduleCard}>
            <span className={styles.moduleLabel}>Upcoming Module</span>
            <h3 className={styles.moduleTitle}>Payment Webhooks</h3>
            <p className={styles.moduleNote}>
              Server-side payment confirmation before kitchen dispatch.
            </p>
          </Card>
          <Card padding="sm" className={styles.moduleCard}>
            <span className={styles.moduleLabel}>Upcoming Module</span>
            <h3 className={styles.moduleTitle}>Live Map Tracking</h3>
            <p className={styles.moduleNote}>
              Leaflet + OpenStreetMap route view with streamed rider coordinates.
            </p>
          </Card>
        </div>
      )}
    </DashboardLayout>
  );
}

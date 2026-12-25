import {
  ChefHat,
  ClipboardList,
  LayoutDashboard,
  Settings,
  Utensils,
} from 'lucide-react';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './DashboardContent.module.css';

const NAV_ITEMS = [
  { label: 'Overview', to: '/dashboard/restaurant', icon: LayoutDashboard, end: true },
  { label: 'Incoming Orders', to: '/dashboard/restaurant/orders', icon: ClipboardList },
  { label: 'Kitchen Queue', to: '/dashboard/restaurant/kitchen', icon: ChefHat },
  { label: 'Menu Management', to: '/dashboard/restaurant/menu', icon: Utensils },
  { label: 'Store Settings', to: '/dashboard/restaurant/settings', icon: Settings },
];

const SECTIONS = {
  overview: {
    title: 'Restaurant Dashboard',
    subtitle: 'Manage incoming order requests, preparation queues, and rider handoffs.',
    icon: ChefHat,
    emptyTitle: 'Kitchen workspace awaiting order backend',
    emptyDescription:
      'Once restaurant authentication and order lifecycle APIs are added, incoming orders and preparation controls will appear in this console.',
  },
  orders: {
    title: 'Incoming Orders',
    subtitle: 'Accept or reject newly placed customer orders.',
    icon: ClipboardList,
    emptyTitle: 'No incoming orders',
    emptyDescription:
      'Order intake endpoints are not built in Part 1. No synthetic orders are displayed.',
  },
  kitchen: {
    title: 'Kitchen Preparation Queue',
    subtitle: 'Advance orders from accepted to preparing and ready-for-pickup.',
    icon: ChefHat,
    emptyTitle: 'Preparation queue is empty',
    emptyDescription:
      'State-machine transitions and automated dispatch triggers will connect here in future parts.',
  },
  menu: {
    title: 'Menu Management',
    subtitle: 'Create and maintain dishes, pricing, and item availability.',
    icon: Utensils,
    emptyTitle: 'Menu catalog not implemented yet',
    emptyDescription:
      'CRUD management for restaurant menu items will be introduced alongside PostgreSQL domain models.',
  },
  settings: {
    title: 'Store Settings',
    subtitle: 'Operating hours, pickup coordinates, and preparation lead times.',
    icon: Settings,
    emptyTitle: 'Store configuration unavailable',
    emptyDescription:
      'Store profile persistence and RBAC permissions will be wired after authentication is implemented.',
  },
};

export function RestaurantDashboard({ section = 'overview' }) {
  const view = SECTIONS[section] || SECTIONS.overview;

  return (
    <DashboardLayout
      roleLabel="Restaurant"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={NAV_ITEMS}
    >
      <Alert tone="info" title="Restaurant modules pending (Part 4+)">
        Your restaurant session is authenticated. Order management and kitchen workflow APIs
        will be connected in upcoming parts.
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
            <h3 className={styles.moduleTitle}>Order State Transitions</h3>
            <p className={styles.moduleNote}>
              Strict transition checks from PLACED to READY_FOR_PICKUP.
            </p>
          </Card>
          <Card padding="sm" className={styles.moduleCard}>
            <span className={styles.moduleLabel}>Upcoming Module</span>
            <h3 className={styles.moduleTitle}>Dispatch Triggers</h3>
            <p className={styles.moduleNote}>
              Enqueue background rider matching as soon as food is confirmed.
            </p>
          </Card>
          <Card padding="sm" className={styles.moduleCard}>
            <span className={styles.moduleLabel}>Upcoming Module</span>
            <h3 className={styles.moduleTitle}>Prep Time Tracking</h3>
            <p className={styles.moduleNote}>
              Feed real kitchen estimates into upcoming ETA calculation services.
            </p>
          </Card>
        </div>
      )}
    </DashboardLayout>
  );
}

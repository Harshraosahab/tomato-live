import {
  ChefHat,
  ClipboardList,
  LayoutDashboard,
  Settings,
  Utensils,
} from 'lucide-react';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { EmptyState } from '../../components/ui/EmptyState';
import { RestaurantOrdersView } from './RestaurantOrdersView';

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
    subtitle: 'Manage incoming order requests and advance kitchen preparation states.',
  },
  orders: {
    title: 'Incoming Orders',
    subtitle: 'Confirm, prepare, mark ready for pickup, or cancel your restaurant orders.',
  },
  kitchen: {
    title: 'Kitchen Preparation Queue',
    subtitle: 'Advance active orders through preparation milestones.',
  },
  menu: {
    title: 'Menu Management',
    subtitle: 'Create and maintain dishes, pricing, and item availability.',
    icon: Utensils,
    emptyTitle: 'Menu administration not implemented in Part 4',
    emptyDescription:
      'Menu CRUD management is reserved for a later part. Menu items are currently read directly from PostgreSQL.',
  },
  settings: {
    title: 'Store Settings',
    subtitle: 'Operating hours, pickup coordinates, and preparation lead times.',
    icon: Settings,
    emptyTitle: 'Store settings not implemented in Part 4',
    emptyDescription:
      'Restaurant configuration endpoints will be introduced in an upcoming part.',
  },
};

export function RestaurantDashboard({ section = 'overview' }) {
  const view = SECTIONS[section] || SECTIONS.overview;
  const showOrders = section === 'overview' || section === 'orders' || section === 'kitchen';

  return (
    <DashboardLayout
      roleLabel="Restaurant"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={NAV_ITEMS}
    >
      {showOrders ? (
        <>
          <Alert tone="info" title="Order management live (Part 4)">
            Only orders belonging to your restaurant are displayed. Status transitions
            are validated by the backend state machine and logged to OrderStatusHistory.
          </Alert>
          <RestaurantOrdersView />
        </>
      ) : (
        <EmptyState
          icon={view.icon}
          title={view.emptyTitle}
          description={view.emptyDescription}
        />
      )}
    </DashboardLayout>
  );
}

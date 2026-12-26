import { Link } from 'react-router-dom';
import {
  Compass,
  CreditCard,
  LayoutDashboard,
  MapPin,
  MessageSquare,
  ShoppingBag,
  ShoppingCart,
} from 'lucide-react';
import { useCart } from '../../hooks/useCart';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import { CustomerRestaurantsView } from './CustomerRestaurantsView';
import { CustomerMenuView } from './CustomerMenuView';
import { CustomerCartCheckoutView } from './CustomerCartCheckoutView';
import { CustomerOrdersView } from './CustomerOrdersView';
import { CustomerOrderDetailView } from './CustomerOrderDetailView';
import { OrderTrackingView } from './OrderTrackingView';
import { CustomerSupportView } from './CustomerSupportView';
import styles from './DashboardContent.module.css';

const SECTIONS = {
  overview: {
    title: 'Customer Dashboard',
    subtitle: 'Browse restaurants, place idempotent orders, and track order statuses.',
  },
  restaurants: {
    title: 'Browse Restaurants',
    subtitle: 'Open partner kitchens ready to accept orders.',
  },
  menu: {
    title: 'Restaurant Menu',
    subtitle: 'Select dishes and quantities to build your order.',
  },
  cart: {
    title: 'Cart & Checkout',
    subtitle: 'Review your items, enter delivery details, and place your order.',
  },
  orders: {
    title: 'My Orders',
    subtitle: 'Real orders placed from your customer account.',
  },
  orderDetail: {
    title: 'Order Details',
    subtitle: 'Line items, authoritative totals, and status history timeline.',
  },
  tracking: {
    title: 'Live Order Tracking',
    subtitle: 'Real-time order status, rider location, and approximate ETA via SSE & OpenStreetMap.',
  },
  orderTracking: {
    title: 'Live Order Tracking',
    subtitle: 'Real-time order status, rider location, and approximate ETA via SSE & OpenStreetMap.',
  },
  payments: {
    title: 'Payment History',
    subtitle: 'Verified payment records and transaction statuses.',
    icon: CreditCard,
    emptyTitle: 'View payment details per order',
    emptyDescription:
      'A standalone payment ledger is not exposed. Open any order in My Orders to initiate, verify, or inspect its payment status.',
  },
  support: {
    title: 'AI Order Support',
    subtitle: 'Ask questions backed by your real order, payment, dispatch, and ETA data.',
  },
};

export function CustomerDashboard({ section = 'overview' }) {
  const { itemCount } = useCart();
  const view = SECTIONS[section] || SECTIONS.overview;

  const navItems = [
    { label: 'Overview', to: '/dashboard/customer', icon: LayoutDashboard, end: true },
    { label: 'Browse Restaurants', to: '/dashboard/customer/restaurants', icon: Compass },
    {
      label: itemCount > 0 ? `Cart (${itemCount})` : 'Cart & Checkout',
      to: '/dashboard/customer/cart',
      icon: ShoppingCart,
    },
    { label: 'My Orders', to: '/dashboard/customer/orders', icon: ShoppingBag },
    { label: 'Live Tracking', to: '/dashboard/customer/tracking', icon: MapPin },
    { label: 'AI Support', to: '/dashboard/customer/support', icon: MessageSquare },
    { label: 'Payment History', to: '/dashboard/customer/payments', icon: CreditCard },
  ];

  return (
    <DashboardLayout
      roleLabel="Customer"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={navItems}
    >
      {section === 'overview' && (
        <>
          <Alert tone="info" title="Ordering, payments, tracking & support">
            Browse open restaurants, place idempotent orders, complete sandbox payments,
            and track live deliveries with SSE updates, OpenStreetMap, and approximate ETA.
          </Alert>
          <div className={styles.introGrid}>
            <Card padding="sm" className={styles.moduleCard}>
              <span className={styles.moduleLabel}>Available Now</span>
              <h3 className={styles.moduleTitle}>Browse Restaurants</h3>
              <p className={styles.moduleNote}>
                Discover open partner kitchens and live available menus.
              </p>
              <Link to="/dashboard/customer/restaurants">
                <Button variant="primary" size="sm">Open Catalog</Button>
              </Link>
            </Card>
            <Card padding="sm" className={styles.moduleCard}>
              <span className={styles.moduleLabel}>Available Now</span>
              <h3 className={styles.moduleTitle}>Cart &amp; Checkout</h3>
              <p className={styles.moduleNote}>
                Submit idempotent orders calculated authoritatively on the backend.
              </p>
              <Link to="/dashboard/customer/cart">
                <Button variant="secondary" size="sm">
                  {itemCount > 0 ? `View Cart (${itemCount})` : 'Open Cart'}
                </Button>
              </Link>
            </Card>
            <Card padding="sm" className={styles.moduleCard}>
              <span className={styles.moduleLabel}>Available Now</span>
              <h3 className={styles.moduleTitle}>My Orders</h3>
              <p className={styles.moduleNote}>
                Inspect real order items, totals, and status history timelines.
              </p>
              <Link to="/dashboard/customer/orders">
                <Button variant="secondary" size="sm">View Orders</Button>
              </Link>
            </Card>
          </div>
        </>
      )}

      {section === 'restaurants' && <CustomerRestaurantsView />}
      {section === 'menu' && <CustomerMenuView />}
      {section === 'cart' && <CustomerCartCheckoutView />}
      {section === 'orders' && <CustomerOrdersView />}
      {section === 'orderDetail' && <CustomerOrderDetailView />}
      {(section === 'tracking' || section === 'orderTracking') && <OrderTrackingView />}
      {section === 'support' && <CustomerSupportView />}

      {section === 'payments' && (
        <EmptyState
          icon={view.icon}
          title={view.emptyTitle}
          description={view.emptyDescription}
        />
      )}
    </DashboardLayout>
  );
}

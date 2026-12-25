export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1';

export const REGISTRATION_ROLES = [
  {
    value: 'customer',
    label: 'Customer',
    description: 'Browse restaurants, place orders, and follow live delivery status.',
  },
  {
    value: 'restaurant',
    label: 'Restaurant',
    description: 'Manage kitchen workflow, menu items, and order handoffs.',
  },
  {
    value: 'rider',
    label: 'Rider',
    description: 'Receive dispatch assignments and share live route updates.',
  },
];

export const DASHBOARD_ROUTES = {
  customer: '/dashboard/customer',
  restaurant: '/dashboard/restaurant',
  rider: '/dashboard/rider',
  admin: '/dashboard/admin',
};

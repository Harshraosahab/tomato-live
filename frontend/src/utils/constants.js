export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1';

export const API_ORIGIN = API_BASE_URL.replace(/\/api\/v1\/?$/, '');
export const AUTH_API_BASE_URL = `${API_ORIGIN}/api/auth`;
export const RESTAURANTS_API_BASE_URL = `${API_ORIGIN}/api/restaurants`;
export const ORDERS_API_BASE_URL = `${API_ORIGIN}/api/orders`;
export const PAYMENTS_API_BASE_URL = `${API_ORIGIN}/api/payments`;
export const RIDERS_API_BASE_URL = `${API_ORIGIN}/api/riders`;
export const SUPPORT_API_BASE_URL = `${API_ORIGIN}/api/support`;

export const ESTIMATED_DELIVERY_FEE = 40;

export const TOKEN_STORAGE_KEY = 'tomato_live_access_token';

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

export const VEHICLE_TYPES = [
  { value: 'bicycle', label: 'Bicycle' },
  { value: 'scooter', label: 'Scooter' },
  { value: 'motorcycle', label: 'Motorcycle' },
  { value: 'car', label: 'Car' },
];

export const DASHBOARD_ROUTES = {
  customer: '/dashboard/customer',
  restaurant: '/dashboard/restaurant',
  rider: '/dashboard/rider',
  admin: '/dashboard/admin',
};

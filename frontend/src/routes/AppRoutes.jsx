import { Route, Routes } from 'react-router-dom';
import { PublicLayout } from '../layouts/PublicLayout';
import { ProtectedRoute } from './ProtectedRoute';
import { LandingPage } from '../pages/LandingPage';
import { LoginPage } from '../pages/auth/LoginPage';
import { RegisterPage } from '../pages/auth/RegisterPage';
import { CustomerDashboard } from '../pages/dashboards/CustomerDashboard';
import { RestaurantDashboard } from '../pages/dashboards/RestaurantDashboard';
import { RiderDashboard } from '../pages/dashboards/RiderDashboard';
import { AdminDashboard } from '../pages/dashboards/AdminDashboard';
import { NotFoundPage } from '../pages/NotFoundPage';

export function AppRoutes() {
  return (
    <Routes>
      {/* Public routes */}
      <Route element={<PublicLayout />}>
        <Route path="/" element={<LandingPage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>

      {/* Customer dashboard routes (UI preview shell in Part 1) */}
      <Route
        path="/dashboard/customer"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="overview" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/restaurants"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="restaurants" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/restaurants/:restaurantId"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="menu" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/cart"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="cart" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/orders"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="orders" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/orders/:orderId"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="orderDetail" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/orders/:orderId/track"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="orderTracking" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/tracking"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="tracking" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/payments"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="payments" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/customer/support"
        element={
          <ProtectedRoute allowedRoles={['customer']}>
            <CustomerDashboard section="support" />
          </ProtectedRoute>
        }
      />

      {/* Restaurant dashboard routes (UI preview shell in Part 1) */}
      <Route
        path="/dashboard/restaurant"
        element={
          <ProtectedRoute allowedRoles={['restaurant']}>
            <RestaurantDashboard section="overview" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/restaurant/orders"
        element={
          <ProtectedRoute allowedRoles={['restaurant']}>
            <RestaurantDashboard section="orders" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/restaurant/kitchen"
        element={
          <ProtectedRoute allowedRoles={['restaurant']}>
            <RestaurantDashboard section="kitchen" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/restaurant/menu"
        element={
          <ProtectedRoute allowedRoles={['restaurant']}>
            <RestaurantDashboard section="menu" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/restaurant/settings"
        element={
          <ProtectedRoute allowedRoles={['restaurant']}>
            <RestaurantDashboard section="settings" />
          </ProtectedRoute>
        }
      />

      {/* Rider dashboard routes (UI preview shell in Part 1) */}
      <Route
        path="/dashboard/rider"
        element={
          <ProtectedRoute allowedRoles={['rider']}>
            <RiderDashboard section="overview" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/rider/offers"
        element={
          <ProtectedRoute allowedRoles={['rider']}>
            <RiderDashboard section="offers" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/rider/batches"
        element={
          <ProtectedRoute allowedRoles={['rider']}>
            <RiderDashboard section="batches" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/rider/route"
        element={
          <ProtectedRoute allowedRoles={['rider']}>
            <RiderDashboard section="route" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/rider/location"
        element={
          <ProtectedRoute allowedRoles={['rider']}>
            <RiderDashboard section="location" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/rider/history"
        element={
          <ProtectedRoute allowedRoles={['rider']}>
            <RiderDashboard section="history" />
          </ProtectedRoute>
        }
      />

      {/* Admin dashboard routes (UI preview shell in Part 1) */}
      <Route
        path="/dashboard/admin"
        element={
          <ProtectedRoute allowedRoles={['admin']}>
            <AdminDashboard section="overview" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/admin/health"
        element={
          <ProtectedRoute allowedRoles={['admin']}>
            <AdminDashboard section="health" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/admin/users"
        element={
          <ProtectedRoute allowedRoles={['admin']}>
            <AdminDashboard section="users" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/admin/dispatch"
        element={
          <ProtectedRoute allowedRoles={['admin']}>
            <AdminDashboard section="dispatch" />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/admin/analytics"
        element={
          <ProtectedRoute allowedRoles={['admin']}>
            <AdminDashboard section="analytics" />
          </ProtectedRoute>
        }
      />
    </Routes>
  );
}

import { Link, Navigate, useLocation } from 'react-router-dom';
import { ShieldAlert } from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { DASHBOARD_ROUTES } from '../utils/constants';
import { Card } from '../components/ui/Card';
import { Button } from '../components/ui/Button';
import { Badge } from '../components/ui/Badge';

/**
 * Role-based route guard backed by AuthContext (which validates the JWT
 * against GET /api/auth/me on load).
 *
 * NOTE: Backend endpoints independently enforce JWT and role authorization.
 */
export function ProtectedRoute({
  children,
  allowedRoles = [],
  enforceAuth = true,
}) {
  const { user, isAuthenticated, loading, logout } = useAuth();
  const location = useLocation();

  if (!enforceAuth) {
    return children;
  }

  if (loading) {
    return (
      <div
        style={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          backgroundColor: 'var(--color-bg)',
          color: 'var(--color-text-secondary)',
          fontSize: '14px',
        }}
        role="status"
      >
        Verifying your session...
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (allowedRoles.length > 0 && !allowedRoles.includes(user.role)) {
    const ownDashboard = DASHBOARD_ROUTES[user.role] || '/';
    return (
      <div
        style={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: '24px',
          backgroundColor: 'var(--color-bg)',
        }}
      >
        <Card
          padding="lg"
          style={{
            maxWidth: '460px',
            width: '100%',
            textAlign: 'center',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: '14px',
          }}
        >
          <div
            style={{
              width: '52px',
              height: '52px',
              borderRadius: '12px',
              backgroundColor: 'var(--color-danger-bg)',
              color: 'var(--color-danger)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <ShieldAlert size={26} aria-hidden="true" />
          </div>
          <Badge tone="danger">HTTP 403 · Access Denied</Badge>
          <h1 style={{ fontSize: '22px', fontWeight: 700 }}>
            You don&apos;t have access to this dashboard
          </h1>
          <p style={{ fontSize: '14px', color: 'var(--color-text-secondary)' }}>
            Your account role is <strong>{user.role}</strong>. This workspace requires{' '}
            <strong>{allowedRoles.join(', ')}</strong> access.
          </p>
          <div
            style={{
              display: 'flex',
              gap: '10px',
              flexWrap: 'wrap',
              justifyContent: 'center',
              marginTop: '6px',
            }}
          >
            <Link to={ownDashboard}>
              <Button variant="primary">Go to My Dashboard</Button>
            </Link>
            <Button variant="secondary" onClick={logout}>
              Log out
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  return children;
}

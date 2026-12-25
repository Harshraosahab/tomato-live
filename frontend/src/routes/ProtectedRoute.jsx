/**
 * Reusable route-guard architecture for role-scoped dashboard routes.
 *
 * IMPORTANT (Part 1 Scope):
 * Authentication and JWT authorization are NOT implemented yet.
 * When `enforceAuth` is false (default in Part 1), this component intentionally
 * passes through to render the dashboard UI shell preview without pretending
 * the user is authenticated. In a future part, connect this guard to real
 * auth state and role claims.
 */
export function ProtectedRoute({
  children,
  allowedRoles = [],
  enforceAuth = false,
}) {
  // Placeholder metadata preserved for future auth integration.
  void allowedRoles;
  void enforceAuth;
  return children;
}

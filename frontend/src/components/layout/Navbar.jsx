import { useState } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import { LogOut, Menu, X } from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { DASHBOARD_ROUTES } from '../../utils/constants';
import { Logo } from '../common/Logo';
import { BackendStatusBadge } from '../common/BackendStatusBadge';
import { Button } from '../ui/Button';
import styles from './Navbar.module.css';

export function Navbar() {
  const { user, isAuthenticated, logout } = useAuth();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);

  const closeMenu = () => setMenuOpen(false);
  const dashboardPath = user?.role ? DASHBOARD_ROUTES[user.role] || '/' : '/login';

  const handleLogout = () => {
    closeMenu();
    logout();
    navigate('/login', { replace: true });
  };

  return (
    <header className={styles.header}>
      <div className={`container ${styles.inner}`}>
        <div className={styles.left}>
          <Logo size="md" />
          <nav className={styles.nav} aria-label="Primary navigation">
            <a href="/#features" className={styles.navLink}>
              Features
            </a>
            <a href="/#how-it-works" className={styles.navLink}>
              How It Works
            </a>
            <a href="/#system-status" className={styles.navLink}>
              System Status
            </a>
            {isAuthenticated && (
              <NavLink
                to={dashboardPath}
                className={({ isActive }) =>
                  `${styles.navLink} ${isActive ? styles.active : ''}`
                }
              >
                Dashboard
              </NavLink>
            )}
          </nav>
        </div>

        <div className={styles.right}>
          <div className={styles.statusDesktop}>
            <BackendStatusBadge compact />
          </div>
          {isAuthenticated ? (
            <>
              <Link to={dashboardPath}>
                <Button variant="ghost" size="sm">
                  {user.full_name}
                </Button>
              </Link>
              <Button variant="secondary" size="sm" onClick={handleLogout}>
                <LogOut size={15} aria-hidden="true" />
                Log out
              </Button>
            </>
          ) : (
            <>
              <Link to="/login">
                <Button variant="ghost" size="sm">
                  Log in
                </Button>
              </Link>
              <Link to="/register">
                <Button variant="primary" size="sm">
                  Get Started
                </Button>
              </Link>
            </>
          )}
        </div>

        <button
          type="button"
          className={styles.mobileToggle}
          onClick={() => setMenuOpen((open) => !open)}
          aria-label="Toggle navigation menu"
          aria-expanded={menuOpen}
        >
          {menuOpen ? <X size={22} /> : <Menu size={22} />}
        </button>
      </div>

      {menuOpen && (
        <div className={styles.mobileDrawer}>
          <nav className={styles.mobileNav} aria-label="Mobile navigation">
            <a href="/#features" onClick={closeMenu} className={styles.mobileLink}>
              Features
            </a>
            <a href="/#how-it-works" onClick={closeMenu} className={styles.mobileLink}>
              How It Works
            </a>
            <a href="/#system-status" onClick={closeMenu} className={styles.mobileLink}>
              System Status
            </a>
            <div className={styles.mobileStatus}>
              <BackendStatusBadge />
            </div>
            {isAuthenticated ? (
              <div className={styles.mobileActions}>
                <Link to={dashboardPath} onClick={closeMenu}>
                  <Button variant="primary" fullWidth>
                    My Dashboard
                  </Button>
                </Link>
                <Button variant="secondary" fullWidth onClick={handleLogout}>
                  Log out
                </Button>
              </div>
            ) : (
              <div className={styles.mobileActions}>
                <Link to="/login" onClick={closeMenu}>
                  <Button variant="secondary" fullWidth>
                    Log in
                  </Button>
                </Link>
                <Link to="/register" onClick={closeMenu}>
                  <Button variant="primary" fullWidth>
                    Get Started
                  </Button>
                </Link>
              </div>
            )}
          </nav>
        </div>
      )}
    </header>
  );
}

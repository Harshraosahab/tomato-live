import { useState } from 'react';
import { Link, NavLink } from 'react-router-dom';
import { Menu, X } from 'lucide-react';
import { Logo } from '../common/Logo';
import { BackendStatusBadge } from '../common/BackendStatusBadge';
import { Button } from '../ui/Button';
import styles from './Navbar.module.css';

export function Navbar() {
  const [menuOpen, setMenuOpen] = useState(false);

  const closeMenu = () => setMenuOpen(false);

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
            <NavLink
              to="/dashboard/customer"
              className={({ isActive }) =>
                `${styles.navLink} ${isActive ? styles.active : ''}`
              }
            >
              Dashboards
            </NavLink>
          </nav>
        </div>

        <div className={styles.right}>
          <div className={styles.statusDesktop}>
            <BackendStatusBadge compact />
          </div>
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
            <Link to="/dashboard/customer" onClick={closeMenu} className={styles.mobileLink}>
              Customer Dashboard
            </Link>
            <Link to="/dashboard/restaurant" onClick={closeMenu} className={styles.mobileLink}>
              Restaurant Dashboard
            </Link>
            <Link to="/dashboard/rider" onClick={closeMenu} className={styles.mobileLink}>
              Rider Dashboard
            </Link>
            <Link to="/dashboard/admin" onClick={closeMenu} className={styles.mobileLink}>
              Admin Dashboard
            </Link>
            <div className={styles.mobileStatus}>
              <BackendStatusBadge />
            </div>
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
          </nav>
        </div>
      )}
    </header>
  );
}

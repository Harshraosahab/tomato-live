import { Link } from 'react-router-dom';
import { Logo } from '../common/Logo';
import styles from './Footer.module.css';

export function Footer() {
  return (
    <footer className={styles.footer}>
      <div className={`container ${styles.grid}`}>
        <div className={styles.brandCol}>
          <Logo size="sm" />
          <p className={styles.tagline}>
            Order dispatch and live delivery tracking platform for customers,
            restaurants, riders, and operations teams.
          </p>
        </div>

        <div className={styles.linkCol}>
          <h4 className={styles.colTitle}>Platform</h4>
          <Link to="/" className={styles.link}>Home</Link>
          <a href="/#features" className={styles.link}>Features</a>
          <a href="/#how-it-works" className={styles.link}>How It Works</a>
          <a href="/#system-status" className={styles.link}>System Health</a>
        </div>

        <div className={styles.linkCol}>
          <h4 className={styles.colTitle}>Workspaces</h4>
          <Link to="/dashboard/customer" className={styles.link}>Customer</Link>
          <Link to="/dashboard/restaurant" className={styles.link}>Restaurant</Link>
          <Link to="/dashboard/rider" className={styles.link}>Rider</Link>
          <Link to="/dashboard/admin" className={styles.link}>Admin</Link>
        </div>

        <div className={styles.linkCol}>
          <h4 className={styles.colTitle}>Account</h4>
          <Link to="/login" className={styles.link}>Log In</Link>
          <Link to="/register" className={styles.link}>Create Account</Link>
        </div>
      </div>

      <div className={`container ${styles.bottom}`}>
        <span>© {new Date().getFullYear()} Tomato Live.</span>
        <span>React 19 · FastAPI · PostgreSQL · Redis</span>
      </div>
    </footer>
  );
}

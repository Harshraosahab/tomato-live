import { useState } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import { Bell, LogOut, Menu, UserCircle2, X, Home } from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { Logo } from '../components/common/Logo';
import { BackendStatusBadge } from '../components/common/BackendStatusBadge';
import { Badge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import styles from './DashboardLayout.module.css';

export function DashboardLayout({
  roleLabel,
  pageTitle,
  pageSubtitle,
  navItems,
  children,
}) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const closeSidebar = () => setSidebarOpen(false);

  const handleLogout = () => {
    logout();
    navigate('/login', { replace: true });
  };

  return (
    <div className={styles.shell}>
      {/* Mobile overlay */}
      {sidebarOpen && (
        <div
          className={styles.backdrop}
          onClick={closeSidebar}
          aria-hidden="true"
        />
      )}

      {/* Sidebar */}
      <aside className={`${styles.sidebar} ${sidebarOpen ? styles.sidebarOpen : ''}`}>
        <div className={styles.sidebarHeader}>
          <Logo size="sm" />
          <button
            type="button"
            className={styles.closeSidebarBtn}
            onClick={closeSidebar}
            aria-label="Close sidebar"
          >
            <X size={18} />
          </button>
        </div>

        <div className={styles.roleTag}>
          <Badge tone="brand">{roleLabel} Workspace</Badge>
          <span className={styles.previewText}>Authenticated</span>
        </div>

        <nav className={styles.sidebarNav} aria-label={`${roleLabel} navigation`}>
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                onClick={closeSidebar}
                className={({ isActive }) =>
                  `${styles.navItem} ${isActive ? styles.navItemActive : ''}`
                }
              >
                <Icon size={18} aria-hidden="true" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>

        <div className={styles.roleSwitcher}>
          <Link to="/" onClick={closeSidebar} className={styles.backHomeLink}>
            <Home size={14} aria-hidden="true" />
            <span>Back to Landing Page</span>
          </Link>
          <Button variant="secondary" size="sm" fullWidth onClick={handleLogout}>
            <LogOut size={15} aria-hidden="true" />
            Log out
          </Button>
        </div>
      </aside>

      {/* Main Column */}
      <div className={styles.main}>
        <header className={styles.topbar}>
          <div className={styles.topbarLeft}>
            <button
              type="button"
              className={styles.menuBtn}
              onClick={() => setSidebarOpen(true)}
              aria-label="Open navigation menu"
            >
              <Menu size={20} />
            </button>
            <div>
              <h1 className={styles.pageTitle}>{pageTitle}</h1>
              {pageSubtitle && <p className={styles.pageSubtitle}>{pageSubtitle}</p>}
            </div>
          </div>

          <div className={styles.topbarRight}>
            <div className={styles.statusWrap}>
              <BackendStatusBadge compact />
            </div>

            <button
              type="button"
              className={styles.iconBtn}
              title="Notifications will be connected in an upcoming part"
              aria-label="Notifications (not yet enabled)"
            >
              <Bell size={18} />
            </button>

            <div className={styles.profileChip}>
              <UserCircle2 size={22} className={styles.profileIcon} aria-hidden="true" />
              <div className={styles.profileMeta}>
                <span className={styles.profileName}>{user?.full_name || 'Account'}</span>
                <span className={styles.profileRole}>{user?.role || roleLabel}</span>
              </div>
            </div>
          </div>
        </header>

        <main className={styles.content}>{children}</main>
      </div>
    </div>
  );
}

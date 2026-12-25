import { useState } from 'react';
import { Link, NavLink } from 'react-router-dom';
import { Bell, Menu, UserCircle2, X, Home } from 'lucide-react';
import { Logo } from '../components/common/Logo';
import { BackendStatusBadge } from '../components/common/BackendStatusBadge';
import { Badge } from '../components/ui/Badge';
import styles from './DashboardLayout.module.css';

const ROLE_SWITCH_LINKS = [
  { label: 'Customer', to: '/dashboard/customer' },
  { label: 'Restaurant', to: '/dashboard/restaurant' },
  { label: 'Rider', to: '/dashboard/rider' },
  { label: 'Admin', to: '/dashboard/admin' },
];

export function DashboardLayout({
  roleLabel,
  pageTitle,
  pageSubtitle,
  navItems,
  children,
}) {
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const closeSidebar = () => setSidebarOpen(false);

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
          <span className={styles.previewText}>UI Shell Preview</span>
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
          <p className={styles.switcherTitle}>Preview other shells</p>
          <div className={styles.switcherGrid}>
            {ROLE_SWITCH_LINKS.map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                onClick={closeSidebar}
                className={({ isActive }) =>
                  `${styles.switcherChip} ${isActive ? styles.switcherChipActive : ''}`
                }
              >
                {link.label}
              </NavLink>
            ))}
          </div>
          <Link to="/" className={styles.backHomeLink}>
            <Home size={14} aria-hidden="true" />
            <span>Back to Landing Page</span>
          </Link>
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
                <span className={styles.profileName}>Guest Preview</span>
                <span className={styles.profileRole}>{roleLabel} (No Auth Yet)</span>
              </div>
            </div>
          </div>
        </header>

        <main className={styles.content}>{children}</main>
      </div>
    </div>
  );
}

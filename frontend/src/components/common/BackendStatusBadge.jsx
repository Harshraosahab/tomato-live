import { RefreshCw } from 'lucide-react';
import { useBackendStatus } from '../../hooks/useBackendStatus';
import styles from './BackendStatusBadge.module.css';

const STATUS_META = {
  checking: { label: 'Checking API...', className: 'checking' },
  connected: { label: 'API & Services Ready', className: 'connected' },
  degraded: { label: 'API Online (Deps Down)', className: 'degraded' },
  offline: { label: 'API Offline', className: 'offline' },
};

export function BackendStatusBadge({ compact = false }) {
  const { connection, refresh } = useBackendStatus();
  const meta = STATUS_META[connection] || STATUS_META.offline;

  return (
    <button
      type="button"
      onClick={refresh}
      className={`${styles.pill} ${styles[meta.className]}`}
      title="Click to re-check backend health and readiness"
    >
      <span className={styles.dot} aria-hidden="true" />
      <span className={styles.label}>
        {compact ? meta.label.replace('API & Services Ready', 'API Ready') : meta.label}
      </span>
      <RefreshCw
        size={12}
        className={`${styles.refreshIcon} ${connection === 'checking' ? styles.spinning : ''}`}
        aria-hidden="true"
      />
    </button>
  );
}

import { AlertCircle, CheckCircle2, Info, AlertTriangle } from 'lucide-react';
import styles from './Alert.module.css';

const ICONS = {
  info: Info,
  success: CheckCircle2,
  warning: AlertTriangle,
  danger: AlertCircle,
};

export function Alert({ tone = 'info', title, children, className = '' }) {
  const Icon = ICONS[tone] || Info;
  return (
    <div className={`${styles.alert} ${styles[tone]} ${className}`} role="status">
      <Icon size={18} className={styles.icon} aria-hidden="true" />
      <div className={styles.content}>
        {title && <p className={styles.title}>{title}</p>}
        <div className={styles.body}>{children}</div>
      </div>
    </div>
  );
}

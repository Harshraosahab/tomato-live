import { Badge } from './Badge';
import styles from './EmptyState.module.css';

export function EmptyState({
  icon: Icon,
  title,
  description,
  plannedLabel = 'Planned for upcoming part',
  action = null,
}) {
  return (
    <div className={styles.wrapper}>
      {Icon && (
        <div className={styles.iconBox}>
          <Icon size={26} strokeWidth={1.75} aria-hidden="true" />
        </div>
      )}
      <Badge tone="neutral">{plannedLabel}</Badge>
      <h3 className={styles.title}>{title}</h3>
      <p className={styles.description}>{description}</p>
      {action && <div className={styles.action}>{action}</div>}
    </div>
  );
}

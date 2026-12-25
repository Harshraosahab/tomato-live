import { Link } from 'react-router-dom';
import styles from './Logo.module.css';

export function Logo({ size = 'md', to = '/' }) {
  const content = (
    <span className={`${styles.logo} ${styles[size]}`}>
      <span className={styles.mark} aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" className={styles.svg}>
          <circle cx="12" cy="13.5" r="6.5" fill="#FFFFFF" />
          <path
            d="M12 6.8C10.9 5.8 9.2 5.7 8.2 6.4C9.4 7.4 10.7 7.8 12 7.6C13.3 7.8 14.6 7.4 15.8 6.4C14.8 5.7 13.1 5.8 12 6.8Z"
            fill="#FFFFFF"
          />
          <circle cx="12" cy="13.5" r="2.2" fill="#E23744" />
        </svg>
      </span>
      <span className={styles.wordmark}>
        Tomato <span className={styles.accent}>Live</span>
      </span>
    </span>
  );

  if (!to) return content;
  return <Link to={to}>{content}</Link>;
}

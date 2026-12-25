import { Link } from 'react-router-dom';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import styles from './NotFoundPage.module.css';

export function NotFoundPage() {
  return (
    <div className={styles.wrapper}>
      <Card padding="lg" className={styles.card}>
        <p className={styles.code}>404</p>
        <h1 className={styles.title}>Page not found</h1>
        <p className={styles.description}>
          The route you requested does not exist in Tomato Live. Use the links below to
          return to the landing page or open one of the dashboard shells.
        </p>
        <div className={styles.actions}>
          <Link to="/">
            <Button variant="primary">Back to Home</Button>
          </Link>
          <Link to="/dashboard/customer">
            <Button variant="secondary">Open Dashboards</Button>
          </Link>
        </div>
      </Card>
    </div>
  );
}

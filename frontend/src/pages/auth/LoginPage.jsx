import { useState } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { Eye, EyeOff } from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { DASHBOARD_ROUTES } from '../../utils/constants';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { Button } from '../../components/ui/Button';
import { Alert } from '../../components/ui/Alert';
import { validateLoginForm } from '../../utils/validators';
import styles from './AuthPage.module.css';

export function LoginPage() {
  const { login, isAuthenticated, user, loading } = useAuth();
  const navigate = useNavigate();

  const [values, setValues] = useState({ email: '', password: '' });
  const [errors, setErrors] = useState({});
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formMessage, setFormMessage] = useState(null);

  if (!loading && isAuthenticated && user?.role) {
    return <Navigate to={DASHBOARD_ROUTES[user.role] || '/'} replace />;
  }

  const handleChange = (event) => {
    const { name, value } = event.target;
    setValues((prev) => ({ ...prev, [name]: value }));
    if (errors[name]) {
      setErrors((prev) => ({ ...prev, [name]: '' }));
    }
    if (formMessage) setFormMessage(null);
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) return;
    setFormMessage(null);

    const validationErrors = validateLoginForm(values);
    if (Object.keys(validationErrors).length > 0) {
      setErrors(validationErrors);
      setFormMessage({
        tone: 'danger',
        title: 'Please fix the highlighted fields',
        text: 'Check your email and password before submitting.',
      });
      return;
    }

    setErrors({});
    setSubmitting(true);

    try {
      const response = await login({
        email: values.email.trim().toLowerCase(),
        password: values.password,
      });
      const destination = DASHBOARD_ROUTES[response.user.role] || '/';
      navigate(destination, { replace: true });
    } catch (error) {
      setFormMessage({
        tone: 'danger',
        title: error.status === 401 ? 'Authentication failed' : 'Unable to sign in',
        text: error.message || 'Please check your credentials and try again.',
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className={styles.wrapper}>
      <Card padding="lg" className={styles.card}>
        <div className={styles.header}>
          <h1 className={styles.title}>Sign in to Tomato Live</h1>
          <p className={styles.subtitle}>
            Sign in to access your role-specific Tomato Live dashboard.
          </p>
        </div>

        {formMessage && (
          <Alert tone={formMessage.tone} title={formMessage.title}>
            {formMessage.text}
          </Alert>
        )}

        <form className={styles.form} onSubmit={handleSubmit} noValidate>
          <Input
            id="login-email"
            name="email"
            type="email"
            label="Email address"
            placeholder="you@example.com"
            autoComplete="email"
            value={values.email}
            onChange={handleChange}
            error={errors.email}
            disabled={submitting}
          />

          <Input
            id="login-password"
            name="password"
            type={showPassword ? 'text' : 'password'}
            label="Password"
            placeholder="Enter your password"
            autoComplete="current-password"
            value={values.password}
            onChange={handleChange}
            error={errors.password}
            disabled={submitting}
            rightElement={
              <button
                type="button"
                className={styles.iconToggle}
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
              >
                {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            }
          />

          <Button type="submit" variant="primary" size="lg" fullWidth loading={submitting}>
            {submitting ? 'Signing in...' : 'Sign in'}
          </Button>
        </form>

        <p className={styles.footerLink}>
          New to Tomato Live?{' '}
          <Link to="/register" className={styles.linkAccent}>
            Create an account
          </Link>
        </p>
      </Card>
    </div>
  );
}

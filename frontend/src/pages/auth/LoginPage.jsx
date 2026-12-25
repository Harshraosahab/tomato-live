import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Eye, EyeOff } from 'lucide-react';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { Button } from '../../components/ui/Button';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { validateLoginForm } from '../../utils/validators';
import styles from './AuthPage.module.css';

export function LoginPage() {
  const [values, setValues] = useState({ email: '', password: '' });
  const [errors, setErrors] = useState({});
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formMessage, setFormMessage] = useState(null);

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

    // Brief UI loading demonstration only — backend authentication is NOT implemented in Part 1.
    await new Promise((resolve) => setTimeout(resolve, 450));
    setSubmitting(false);

    setFormMessage({
      tone: 'warning',
      title: 'Authentication backend not implemented yet',
      text: 'Form validation succeeded. JWT login and session management are scheduled for an upcoming part.',
    });
  };

  return (
    <div className={styles.wrapper}>
      <Card padding="lg" className={styles.card}>
        <div className={styles.header}>
          <Badge tone="neutral">Part 1 · UI Only</Badge>
          <h1 className={styles.title}>Sign in to Tomato Live</h1>
          <p className={styles.subtitle}>
            Enter your account credentials to preview the sign-in flow.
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
            {submitting ? 'Validating...' : 'Sign in'}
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

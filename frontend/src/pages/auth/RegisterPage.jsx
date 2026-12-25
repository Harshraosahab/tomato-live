import { useState } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { Bike, Eye, EyeOff, Store, User } from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import {
  DASHBOARD_ROUTES,
  REGISTRATION_ROLES,
  VEHICLE_TYPES,
} from '../../utils/constants';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { Button } from '../../components/ui/Button';
import { Alert } from '../../components/ui/Alert';
import { validateRegisterForm } from '../../utils/validators';
import styles from './AuthPage.module.css';

const ROLE_ICONS = {
  customer: User,
  restaurant: Store,
  rider: Bike,
};

export function RegisterPage() {
  const { register, isAuthenticated, user, loading } = useAuth();
  const navigate = useNavigate();

  const [values, setValues] = useState({
    fullName: '',
    email: '',
    phone: '',
    password: '',
    confirmPassword: '',
    role: 'customer',
    vehicleType: 'scooter',
  });
  const [errors, setErrors] = useState({});
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formMessage, setFormMessage] = useState(null);

  if (!loading && isAuthenticated && user?.role) {
    return <Navigate to={DASHBOARD_ROUTES[user.role] || '/'} replace />;
  }

  const selectedRoleMeta = REGISTRATION_ROLES.find((r) => r.value === values.role);

  const handleChange = (event) => {
    const { name, value } = event.target;
    setValues((prev) => ({ ...prev, [name]: value }));
    if (errors[name]) {
      setErrors((prev) => ({ ...prev, [name]: '' }));
    }
    if (formMessage) setFormMessage(null);
  };

  const handleRoleSelect = (role) => {
    setValues((prev) => ({ ...prev, role }));
    if (errors.role) {
      setErrors((prev) => ({ ...prev, role: '' }));
    }
    if (formMessage) setFormMessage(null);
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) return;
    setFormMessage(null);

    const validationErrors = validateRegisterForm(values);
    if (Object.keys(validationErrors).length > 0) {
      setErrors(validationErrors);
      setFormMessage({
        tone: 'danger',
        title: 'Registration form has validation errors',
        text: 'Please review the highlighted fields and try again.',
      });
      return;
    }

    setErrors({});
    setSubmitting(true);

    try {
      const payload = {
        full_name: values.fullName.trim(),
        email: values.email.trim().toLowerCase(),
        phone_number: values.phone.trim(),
        password: values.password,
        role: values.role,
      };
      if (values.role === 'rider') {
        payload.vehicle_type = values.vehicleType;
      }

      const response = await register(payload);
      const destination = DASHBOARD_ROUTES[response.user.role] || '/';
      navigate(destination, { replace: true });
    } catch (error) {
      const detailText =
        error.details && error.details.length > 0
          ? error.details.map((d) => `${d.field ? `${d.field}: ` : ''}${d.message}`).join(' ')
          : error.message || 'Unable to complete registration. Please try again.';
      setFormMessage({
        tone: 'danger',
        title:
          error.status === 409
            ? 'Email already registered'
            : error.status === 403
            ? 'Registration not permitted'
            : 'Registration failed',
        text: detailText,
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className={styles.wrapper}>
      <Card padding="lg" className={`${styles.card} ${styles.cardWide}`}>
        <div className={styles.header}>
          <h1 className={styles.title}>Create your Tomato Live account</h1>
          <p className={styles.subtitle}>
            Choose your account role to get started. Admin accounts cannot be publicly registered.
          </p>
        </div>

        {formMessage && (
          <Alert tone={formMessage.tone} title={formMessage.title}>
            {formMessage.text}
          </Alert>
        )}

        <form className={styles.form} onSubmit={handleSubmit} noValidate>
          <div className={styles.roleGroup}>
            <span className={styles.roleLabel}>Select account role</span>
            <div className={styles.roleGrid} role="radiogroup" aria-label="Account role">
              {REGISTRATION_ROLES.map((role) => {
                const Icon = ROLE_ICONS[role.value];
                const isSelected = values.role === role.value;
                return (
                  <button
                    key={role.value}
                    type="button"
                    role="radio"
                    aria-checked={isSelected}
                    disabled={submitting}
                    onClick={() => handleRoleSelect(role.value)}
                    className={`${styles.roleOption} ${
                      isSelected ? styles.roleSelected : ''
                    }`}
                  >
                    <Icon size={18} aria-hidden="true" />
                    <span>{role.label}</span>
                  </button>
                );
              })}
            </div>
            {selectedRoleMeta && (
              <p className={styles.roleDescription}>{selectedRoleMeta.description}</p>
            )}
            {errors.role && (
              <p className={styles.roleError} role="alert">
                {errors.role}
              </p>
            )}
          </div>

          {values.role === 'rider' && (
            <div className={styles.roleGroup}>
              <label htmlFor="register-vehicle-type" className={styles.roleLabel}>
                Vehicle type
              </label>
              <select
                id="register-vehicle-type"
                name="vehicleType"
                value={values.vehicleType}
                onChange={handleChange}
                disabled={submitting}
                style={{
                  height: '42px',
                  padding: '0 12px',
                  borderRadius: 'var(--radius-md)',
                  border: '1px solid var(--color-border-strong)',
                  backgroundColor: 'var(--color-surface)',
                  color: 'var(--color-text)',
                }}
              >
                {VEHICLE_TYPES.map((vt) => (
                  <option key={vt.value} value={vt.value}>
                    {vt.label}
                  </option>
                ))}
              </select>
            </div>
          )}

          <Input
            id="register-fullname"
            name="fullName"
            type="text"
            label="Full name"
            placeholder="Aarav Sharma"
            autoComplete="name"
            value={values.fullName}
            onChange={handleChange}
            error={errors.fullName}
            disabled={submitting}
          />

          <Input
            id="register-email"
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
            id="register-phone"
            name="phone"
            type="tel"
            label="Phone number"
            placeholder="+91 98765 43210"
            autoComplete="tel"
            value={values.phone}
            onChange={handleChange}
            error={errors.phone}
            disabled={submitting}
          />

          <Input
            id="register-password"
            name="password"
            type={showPassword ? 'text' : 'password'}
            label="Password"
            placeholder="Minimum 8 characters"
            autoComplete="new-password"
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

          <Input
            id="register-confirm-password"
            name="confirmPassword"
            type={showConfirmPassword ? 'text' : 'password'}
            label="Confirm password"
            placeholder="Re-enter your password"
            autoComplete="new-password"
            value={values.confirmPassword}
            onChange={handleChange}
            error={errors.confirmPassword}
            disabled={submitting}
            rightElement={
              <button
                type="button"
                className={styles.iconToggle}
                onClick={() => setShowConfirmPassword((prev) => !prev)}
                aria-label={
                  showConfirmPassword ? 'Hide confirm password' : 'Show confirm password'
                }
              >
                {showConfirmPassword ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            }
          />

          <Button type="submit" variant="primary" size="lg" fullWidth loading={submitting}>
            {submitting ? 'Creating account...' : 'Create account'}
          </Button>
        </form>

        <p className={styles.footerLink}>
          Already have an account?{' '}
          <Link to="/login" className={styles.linkAccent}>
            Sign in
          </Link>
        </p>
      </Card>
    </div>
  );
}

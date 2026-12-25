import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Bike, Eye, EyeOff, Store, User } from 'lucide-react';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { Button } from '../../components/ui/Button';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { REGISTRATION_ROLES } from '../../utils/constants';
import { validateRegisterForm } from '../../utils/validators';
import styles from './AuthPage.module.css';

const ROLE_ICONS = {
  customer: User,
  restaurant: Store,
  rider: Bike,
};

export function RegisterPage() {
  const [values, setValues] = useState({
    fullName: '',
    email: '',
    phone: '',
    password: '',
    confirmPassword: '',
    role: 'customer',
  });
  const [errors, setErrors] = useState({});
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formMessage, setFormMessage] = useState(null);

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

    // Brief UI loading demonstration only — account creation backend is NOT implemented in Part 1.
    await new Promise((resolve) => setTimeout(resolve, 450));
    setSubmitting(false);

    setFormMessage({
      tone: 'warning',
      title: 'Account creation backend not implemented yet',
      text: `Validation passed for the ${selectedRoleMeta?.label || values.role} role. No account was created because registration endpoints are planned for a future part.`,
    });
  };

  return (
    <div className={styles.wrapper}>
      <Card padding="lg" className={`${styles.card} ${styles.cardWide}`}>
        <div className={styles.header}>
          <Badge tone="neutral">Part 1 · UI Only</Badge>
          <h1 className={styles.title}>Create your Tomato Live account</h1>
          <p className={styles.subtitle}>
            Choose a role and preview the registration form and validation rules.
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
            {submitting ? 'Validating...' : 'Validate registration'}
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

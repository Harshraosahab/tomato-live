import { useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, Minus, Plus, ShoppingCart, Trash2 } from 'lucide-react';
import { useCart } from '../../hooks/useCart';
import { createOrder } from '../../services/orderService';
import { formatCurrency, formatOrderStatus } from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import { Input } from '../../components/ui/Input';
import styles from './Ordering.module.css';

export function CustomerCartCheckoutView() {
  const {
    restaurant,
    items,
    estimatedSubtotal,
    estimatedDeliveryFee,
    estimatedTotal,
    updateQuantity,
    removeItem,
    clearCart,
    getOrCreateCheckoutKey,
    resetCheckoutKey,
  } = useCart();

  const [deliveryAddress, setDeliveryAddress] = useState('');
  const [latitude, setLatitude] = useState('');
  const [longitude, setLongitude] = useState('');
  const [fieldErrors, setFieldErrors] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const [placedOrder, setPlacedOrder] = useState(null);
  const [wasReplay, setWasReplay] = useState(false);
  const [activeIdemKey, setActiveIdemKey] = useState('');

  const handleFieldChange = (setter, key) => (event) => {
    setter(event.target.value);
    resetCheckoutKey();
    setSubmitError('');
    if (fieldErrors[key]) {
      setFieldErrors((prev) => ({ ...prev, [key]: '' }));
    }
  };

  const validateDelivery = () => {
    const errors = {};
    if (!deliveryAddress || deliveryAddress.trim().length < 4) {
      errors.deliveryAddress = 'Enter a delivery address (minimum 4 characters).';
    }
    const latNum = Number(latitude);
    if (latitude.trim() === '' || Number.isNaN(latNum) || latNum < -90 || latNum > 90) {
      errors.latitude = 'Enter a valid latitude between -90 and 90.';
    }
    const lngNum = Number(longitude);
    if (longitude.trim() === '' || Number.isNaN(lngNum) || lngNum < -180 || lngNum > 180) {
      errors.longitude = 'Enter a valid longitude between -180 and 180.';
    }
    return errors;
  };

  const handleCheckout = async (event) => {
    event.preventDefault();
    if (submitting || items.length === 0 || !restaurant) return;
    setSubmitError('');

    const validationErrors = validateDelivery();
    if (Object.keys(validationErrors).length > 0) {
      setFieldErrors(validationErrors);
      return;
    }

    setFieldErrors({});
    const payload = {
      restaurant_id: restaurant.id,
      items: items.map((entry) => ({
        menu_item_id: entry.menuItem.id,
        quantity: entry.quantity,
      })),
      delivery_address: deliveryAddress.trim(),
      delivery_latitude: Number(latitude).toFixed(6),
      delivery_longitude: Number(longitude).toFixed(6),
    };

    const fingerprint = JSON.stringify(payload);
    // Reuses the exact same Idempotency-Key when retrying the same attempt after a timeout/error.
    const idemKey = getOrCreateCheckoutKey(fingerprint);
    setActiveIdemKey(idemKey);

    setSubmitting(true);
    try {
      const result = await createOrder(payload, idemKey);
      setPlacedOrder(result.data);
      setWasReplay(result.isReplay);
      clearCart();
    } catch (err) {
      setSubmitError(
        err.message ||
          'Order request failed. You can safely retry; your Idempotency-Key will be reused.'
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (placedOrder) {
    return (
      <Card padding="lg" className={styles.orderCard}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <CheckCircle2 size={26} color="var(--color-success)" aria-hidden="true" />
          <h2 className={styles.restName}>
            {wasReplay ? 'Order retrieved (idempotent replay)' : 'Order placed successfully'}
          </h2>
        </div>
        <p className={styles.orderId}>Order ID: {placedOrder.id}</p>
        <div className={styles.orderMetaRow}>
          <Badge tone="warning">{formatOrderStatus(placedOrder.status)}</Badge>
          <span>Restaurant: <strong>{placedOrder.restaurant_name}</strong></span>
          <span>Authoritative Total: <strong>{formatCurrency(placedOrder.total)}</strong></span>
        </div>
        <Alert tone="info" title="Next step: Complete sandbox payment">
          Payment status is <strong>{placedOrder.payment_status}</strong>. Open Order
          Details to initiate and verify a local sandbox payment (no real charge).
        </Alert>
        <div className={styles.actionRow}>
          <Link to={`/dashboard/customer/orders/${placedOrder.id}`}>
            <Button variant="primary" size="sm">
              Pay &amp; View Order Details
            </Button>
          </Link>
          <Link to="/dashboard/customer/orders">
            <Button variant="secondary" size="sm">
              All My Orders
            </Button>
          </Link>
        </div>
      </Card>
    );
  }

  if (items.length === 0 || !restaurant) {
    return (
      <EmptyState
        icon={ShoppingCart}
        plannedLabel="Cart"
        title="Your cart is empty"
        description="Browse open restaurants and add dishes to place an order."
        action={
          <Link to="/dashboard/customer/restaurants">
            <Button variant="primary" size="sm">
              Browse Restaurants
            </Button>
          </Link>
        }
      />
    );
  }

  return (
    <div className={styles.menuLayout}>
      <Card padding="md" className={styles.orderCard}>
        <div className={styles.restHead}>
          <div>
            <h2 className={styles.restName}>Cart Items</h2>
            <p className={styles.noteText}>Restaurant: {restaurant.name}</p>
          </div>
          <Button variant="ghost" size="sm" onClick={clearCart} disabled={submitting}>
            Clear Cart
          </Button>
        </div>

        <div>
          {items.map(({ menuItem, quantity }) => (
            <div key={menuItem.id} className={styles.cartItemRow}>
              <div className={styles.menuItemInfo}>
                <span className={styles.menuItemName}>{menuItem.name}</span>
                <span className={styles.noteText}>
                  {formatCurrency(menuItem.price)} each · Est.{' '}
                  {formatCurrency(Number(menuItem.price) * quantity)}
                </span>
              </div>

              <div className={styles.qtyControls}>
                <button
                  type="button"
                  className={styles.qtyBtn}
                  disabled={submitting}
                  aria-label={`Decrease ${menuItem.name}`}
                  onClick={() => updateQuantity(menuItem.id, quantity - 1)}
                >
                  <Minus size={14} />
                </button>
                <span className={styles.qtyValue}>{quantity}</span>
                <button
                  type="button"
                  className={styles.qtyBtn}
                  disabled={submitting}
                  aria-label={`Increase ${menuItem.name}`}
                  onClick={() => updateQuantity(menuItem.id, quantity + 1)}
                >
                  <Plus size={14} />
                </button>
                <button
                  type="button"
                  className={styles.qtyBtn}
                  disabled={submitting}
                  aria-label={`Remove ${menuItem.name}`}
                  onClick={() => removeItem(menuItem.id)}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            </div>
          ))}
        </div>
      </Card>

      <Card padding="md" className={styles.summaryCard}>
        <h3 className={styles.restName}>Delivery &amp; Checkout</h3>

        {submitError && (
          <Alert tone="danger" title="Checkout failed">
            {submitError}
          </Alert>
        )}

        <form onSubmit={handleCheckout} className={styles.formStack} noValidate>
          <Input
            id="checkout-address"
            label="Delivery address"
            placeholder="45 Indiranagar 100ft Rd, Bengaluru"
            value={deliveryAddress}
            onChange={handleFieldChange(setDeliveryAddress, 'deliveryAddress')}
            error={fieldErrors.deliveryAddress}
            disabled={submitting}
          />

          <div className={styles.coordGrid}>
            <Input
              id="checkout-lat"
              type="number"
              step="any"
              label="Latitude"
              placeholder="12.971600"
              value={latitude}
              onChange={handleFieldChange(setLatitude, 'latitude')}
              error={fieldErrors.latitude}
              disabled={submitting}
            />
            <Input
              id="checkout-lng"
              type="number"
              step="any"
              label="Longitude"
              placeholder="77.594600"
              value={longitude}
              onChange={handleFieldChange(setLongitude, 'longitude')}
              error={fieldErrors.longitude}
              disabled={submitting}
            />
          </div>

          <div className={styles.summaryRow}>
            <span>Est. Subtotal</span>
            <span>{formatCurrency(estimatedSubtotal)}</span>
          </div>
          <div className={styles.summaryRow}>
            <span>Est. Delivery Fee</span>
            <span>{formatCurrency(estimatedDeliveryFee)}</span>
          </div>
          <div className={styles.summaryTotal}>
            <span>Estimated Total</span>
            <span>{formatCurrency(estimatedTotal)}</span>
          </div>
          <p className={styles.noteText}>
            Final prices and totals are calculated strictly by the backend from database
            menu prices.
          </p>
          {activeIdemKey && (
            <p className={styles.noteText}>
              Active Idempotency-Key: <code>{activeIdemKey}</code>
            </p>
          )}

          <Button type="submit" variant="primary" size="lg" fullWidth loading={submitting}>
            {submitting ? 'Placing order...' : 'Place Order'}
          </Button>
        </form>
      </Card>
    </div>
  );
}

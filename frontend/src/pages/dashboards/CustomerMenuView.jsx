import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, MapPin, Minus, Plus, ShoppingCart, Utensils } from 'lucide-react';
import { fetchRestaurantMenu } from '../../services/orderService';
import { useCart } from '../../hooks/useCart';
import { formatCurrency } from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './Ordering.module.css';

export function CustomerMenuView() {
  const { restaurantId } = useParams();
  const {
    restaurant: cartRestaurant,
    items: cartItems,
    itemCount,
    estimatedSubtotal,
    estimatedDeliveryFee,
    estimatedTotal,
    addItem,
    updateQuantity,
    clearCart,
  } = useCart();

  const [restaurant, setRestaurant] = useState(null);
  const [menuItems, setMenuItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [cartNotice, setCartNotice] = useState(null);

  const loadMenu = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await fetchRestaurantMenu(restaurantId);
      setRestaurant(data.restaurant);
      setMenuItems(data.items || []);
    } catch (err) {
      setError(err.message || 'Unable to load menu for this restaurant.');
    } finally {
      setLoading(false);
    }
  }, [restaurantId]);

  useEffect(() => {
    loadMenu();
  }, [loadMenu]);

  const getCartQuantity = (menuItemId) => {
    if (!cartRestaurant || cartRestaurant.id !== restaurant?.id) return 0;
    const found = cartItems.find((entry) => entry.menuItem.id === menuItemId);
    return found ? found.quantity : 0;
  };

  const handleAdd = (menuItem) => {
    setCartNotice(null);
    const result = addItem(restaurant, menuItem, 1);
    if (!result.ok && result.reason === 'DIFFERENT_RESTAURANT') {
      setCartNotice({
        tone: 'warning',
        text: `Your cart already contains items from "${result.currentRestaurantName}". Clear your cart to order from "${restaurant.name}".`,
      });
    }
  };

  if (loading) {
    return (
      <Card padding="md">
        <p className={styles.restDesc}>Loading restaurant menu...</p>
      </Card>
    );
  }

  if (error || !restaurant) {
    return (
      <>
        <Alert tone="danger" title="Menu unavailable">
          {error || 'Restaurant not found.'}
        </Alert>
        <Link to="/dashboard/customer/restaurants">
          <Button variant="secondary" size="sm">
            <ArrowLeft size={14} aria-hidden="true" />
            Back to Restaurants
          </Button>
        </Link>
      </>
    );
  }

  return (
    <>
      <div className={styles.toolbar}>
        <Link to="/dashboard/customer/restaurants">
          <Button variant="ghost" size="sm">
            <ArrowLeft size={14} aria-hidden="true" />
            Back to Restaurants
          </Button>
        </Link>
        <Link to="/dashboard/customer/cart">
          <Button variant="primary" size="sm">
            <ShoppingCart size={14} aria-hidden="true" />
            Cart ({itemCount})
          </Button>
        </Link>
      </div>

      <Card padding="md" className={styles.restCard}>
        <div className={styles.restHead}>
          <h2 className={styles.restName}>{restaurant.name}</h2>
          <Badge tone="success">Open</Badge>
        </div>
        {restaurant.description && <p className={styles.restDesc}>{restaurant.description}</p>}
        <p className={styles.restAddress}>
          <MapPin size={14} aria-hidden="true" />
          <span>{restaurant.address}</span>
        </p>
      </Card>

      {cartNotice && (
        <Alert tone={cartNotice.tone} title="Different restaurant in cart">
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            <span>{cartNotice.text}</span>
            <div>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  clearCart();
                  setCartNotice(null);
                }}
              >
                Clear Cart
              </Button>
            </div>
          </div>
        </Alert>
      )}

      <div className={styles.menuLayout}>
        <div className={styles.menuList}>
          {menuItems.length === 0 ? (
            <EmptyState
              icon={Utensils}
              plannedLabel="Live Menu"
              title="No menu items available"
              description="This restaurant currently has no available dishes to order."
            />
          ) : (
            menuItems.map((item) => {
              const qty = getCartQuantity(item.id);
              return (
                <Card key={item.id} padding="sm" className={styles.menuItemCard}>
                  <div className={styles.menuItemInfo}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <h3 className={styles.menuItemName}>{item.name}</h3>
                      {!item.is_available && <Badge tone="danger">Unavailable</Badge>}
                    </div>
                    {item.description && (
                      <p className={styles.menuItemDesc}>{item.description}</p>
                    )}
                    <p className={styles.menuItemPrice}>{formatCurrency(item.price)}</p>
                  </div>

                  <div>
                    {!item.is_available ? (
                      <Button variant="secondary" size="sm" disabled>
                        Unavailable
                      </Button>
                    ) : qty > 0 ? (
                      <div className={styles.qtyControls}>
                        <button
                          type="button"
                          className={styles.qtyBtn}
                          aria-label={`Decrease quantity of ${item.name}`}
                          onClick={() => updateQuantity(item.id, qty - 1)}
                        >
                          <Minus size={14} />
                        </button>
                        <span className={styles.qtyValue}>{qty}</span>
                        <button
                          type="button"
                          className={styles.qtyBtn}
                          aria-label={`Increase quantity of ${item.name}`}
                          onClick={() => updateQuantity(item.id, qty + 1)}
                        >
                          <Plus size={14} />
                        </button>
                      </div>
                    ) : (
                      <Button variant="soft" size="sm" onClick={() => handleAdd(item)}>
                        Add
                      </Button>
                    )}
                  </div>
                </Card>
              );
            })
          )}
        </div>

        <Card padding="md" className={styles.summaryCard}>
          <h3 className={styles.restName}>Your Cart</h3>
          {cartItems.length === 0 ? (
            <p className={styles.restDesc}>Add items from the menu to begin checkout.</p>
          ) : (
            <>
              <p className={styles.noteText}>
                From <strong>{cartRestaurant?.name}</strong>
              </p>
              <div className={styles.summaryRow}>
                <span>Est. Subtotal ({itemCount} items)</span>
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
                Estimates are for display only. Final totals are calculated authoritatively
                by the backend using database menu prices.
              </p>
              <Link to="/dashboard/customer/cart">
                <Button variant="primary" fullWidth>
                  Proceed to Checkout
                </Button>
              </Link>
            </>
          )}
        </Card>
      </div>
    </>
  );
}

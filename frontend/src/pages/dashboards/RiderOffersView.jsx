import { useCallback, useEffect, useRef, useState } from 'react';
import { Bike, Check, Clock, MapPin, PackageCheck, RefreshCw, Truck, X } from 'lucide-react';
import {
  acceptRiderOffer,
  fetchMyRiderStatus,
  fetchRiderOffers,
  rejectRiderOffer,
} from '../../services/riderService';
import { updateOrderStatus } from '../../services/orderService';
import {
  formatCurrency,
  formatDateTime,
  formatOrderStatus,
  getOfferBadgeTone,
} from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './Ordering.module.css';

const POLL_INTERVAL_MS = 5000;

function computeRemainingSeconds(expiresAt, serverStatus) {
  if (serverStatus !== 'pending' || !expiresAt) return 0;
  const expiresMs = new Date(expiresAt).getTime();
  if (Number.isNaN(expiresMs)) return 0;
  return Math.max(0, Math.ceil((expiresMs - Date.now()) / 1000));
}

export function RiderOffersView() {
  const [riderId, setRiderId] = useState(null);
  const [offers, setOffers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [actionKey, setActionKey] = useState(null);
  const [error, setError] = useState('');
  const [actionFeedback, setActionFeedback] = useState(null);
  const [, setTick] = useState(0);

  const riderIdRef = useRef(null);

  const loadOffers = useCallback(async ({ silent = false } = {}) => {
    if (silent) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError('');
    try {
      let currentRiderId = riderIdRef.current;
      if (!currentRiderId) {
        const me = await fetchMyRiderStatus();
        currentRiderId = me.profile?.id || null;
        riderIdRef.current = currentRiderId;
        setRiderId(currentRiderId);
      }
      if (!currentRiderId) {
        throw new Error('Unable to determine your rider profile ID.');
      }
      const data = await fetchRiderOffers(currentRiderId);
      setOffers(Array.isArray(data?.offers) ? data.offers : []);
    } catch (err) {
      setError(err.message || 'Unable to load incoming delivery offers.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadOffers({ silent: false });
    const pollId = window.setInterval(() => {
      loadOffers({ silent: true });
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(pollId);
  }, [loadOffers]);

  // 1-second visual countdown tick (authoritative expiry is enforced on the backend).
  useEffect(() => {
    const hasPending = offers.some((o) => o.offer_status === 'pending');
    if (!hasPending) return undefined;
    const timerId = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(timerId);
  }, [offers]);

  const handleAccept = async (offerId) => {
    if (!riderId || actionKey) return;
    setActionKey(`${offerId}:accept`);
    setActionFeedback(null);
    setError('');
    try {
      const res = await acceptRiderOffer(riderId, offerId);
      setActionFeedback({
        tone: 'success',
        title: 'Offer accepted',
        text: res.message || 'Order assigned to you.',
      });
      window.dispatchEvent(new Event('tomato:rider-status-changed'));
      await loadOffers({ silent: true });
    } catch (err) {
      setActionFeedback({
        tone: 'danger',
        title: 'Could not accept offer',
        text: err.message || 'The offer may have expired or is no longer available.',
      });
      await loadOffers({ silent: true });
    } finally {
      setActionKey(null);
    }
  };

  const handleReject = async (offerId) => {
    if (!riderId || actionKey) return;
    setActionKey(`${offerId}:reject`);
    setActionFeedback(null);
    setError('');
    try {
      const res = await rejectRiderOffer(riderId, offerId);
      setActionFeedback({
        tone: 'info',
        title: 'Offer rejected',
        text: res.message || 'Offer rejected and returned to dispatch queue.',
      });
      await loadOffers({ silent: true });
    } catch (err) {
      setActionFeedback({
        tone: 'danger',
        title: 'Could not reject offer',
        text: err.message || 'Unable to reject this offer.',
      });
      await loadOffers({ silent: true });
    } finally {
      setActionKey(null);
    }
  };

  const handleOrderTransition = async (offer, targetStatus, successTitle, successText) => {
    if (actionKey) return;
    setActionKey(`${offer.offer_id}:${targetStatus}`);
    setActionFeedback(null);
    setError('');
    try {
      await updateOrderStatus(offer.order_id, targetStatus);
      setActionFeedback({
        tone: 'success',
        title: successTitle,
        text: successText,
      });
      window.dispatchEvent(new Event('tomato:rider-status-changed'));
      await loadOffers({ silent: true });
    } catch (err) {
      setActionFeedback({
        tone: 'danger',
        title: 'Could not update order status',
        text: err.message || 'Unable to transition order status.',
      });
      await loadOffers({ silent: true });
    } finally {
      setActionKey(null);
    }
  };

  return (
    <>
      <div className={styles.toolbar}>
        <span className={styles.noteText}>
          Polls backend every 5 seconds. The 30-second countdown is a visual guide only;
          offer expiry is enforced authoritatively by the dispatch worker and backend API.
        </span>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => loadOffers({ silent: true })}
          disabled={refreshing || loading}
        >
          <RefreshCw size={14} aria-hidden="true" />
          {refreshing ? 'Refreshing...' : 'Refresh Offers'}
        </Button>
      </div>

      {error && (
        <Alert tone="danger" title="Offers unavailable">
          {error}
        </Alert>
      )}

      {actionFeedback && (
        <Alert tone={actionFeedback.tone} title={actionFeedback.title}>
          {actionFeedback.text}
        </Alert>
      )}

      {loading ? (
        <Card padding="md">
          <p className={styles.restDesc}>Loading delivery offers...</p>
        </Card>
      ) : offers.length === 0 ? (
        <EmptyState
          icon={Bike}
          plannedLabel="Offers"
          title="No delivery offers right now"
          description="Ensure your availability is set to available and live GPS sharing is active so the background dispatch worker can select you for nearby ready orders."
        />
      ) : (
        <div className={styles.orderList}>
          {offers.map((offer) => {
            const remaining = computeRemainingSeconds(offer.expires_at, offer.offer_status);
            const visuallyExpired =
              offer.offer_status === 'expired' ||
              (offer.offer_status === 'pending' && remaining <= 0);
            const effectiveStatus = visuallyExpired ? 'expired' : offer.offer_status;
            const canAct = offer.offer_status === 'pending' && !visuallyExpired;
            const isAccepting = actionKey === `${offer.offer_id}:accept`;
            const isRejecting = actionKey === `${offer.offer_id}:reject`;
            const isPickingUp = actionKey === `${offer.offer_id}:picked_up`;
            const isDelivering = actionKey === `${offer.offer_id}:delivered`;
            const canPickUp =
              effectiveStatus === 'accepted' && offer.order_status === 'assigned';
            const canDeliver =
              effectiveStatus === 'accepted' &&
              (offer.order_status === 'picked_up' || offer.order_status === 'in_transit');

            return (
              <Card key={offer.offer_id} padding="md" className={styles.orderCard}>
                <div className={styles.orderHeader}>
                  <div>
                    <h3 className={styles.restName}>{offer.restaurant_name}</h3>
                    <p className={styles.orderId}>Order: {offer.order_id}</p>
                    <p className={styles.orderId}>Offer: {offer.offer_id}</p>
                  </div>
                  <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                    <Badge tone={getOfferBadgeTone(effectiveStatus)}>
                      Offer: {formatOrderStatus(effectiveStatus)}
                    </Badge>
                    {canAct && (
                      <Badge tone={remaining <= 10 ? 'danger' : 'warning'}>
                        <Clock size={12} aria-hidden="true" style={{ marginRight: 4 }} />
                        {remaining}s left
                      </Badge>
                    )}
                    {visuallyExpired && <Badge tone="neutral">Expired</Badge>}
                  </div>
                </div>

                <div className={styles.orderMetaRow}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    <MapPin size={13} aria-hidden="true" />
                    <strong>Pickup:</strong> {offer.pickup_address} (
                    {Number(offer.pickup_latitude).toFixed(4)},{' '}
                    {Number(offer.pickup_longitude).toFixed(4)})
                  </span>
                </div>
                <div className={styles.orderMetaRow}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    <MapPin size={13} aria-hidden="true" />
                    <strong>Drop-off:</strong> {offer.delivery_address} (
                    {Number(offer.delivery_latitude).toFixed(4)},{' '}
                    {Number(offer.delivery_longitude).toFixed(4)})
                  </span>
                </div>

                <div className={styles.orderMetaRow}>
                  <span>
                    Order Total: <strong>{formatCurrency(offer.order_total)}</strong>
                  </span>
                  <span>Received: {formatDateTime(offer.created_at)}</span>
                  <span>Expires: {formatDateTime(offer.expires_at)}</span>
                </div>

                {canAct ? (
                  <div className={styles.actionRow}>
                    <Button
                      variant="primary"
                      size="sm"
                      loading={isAccepting}
                      disabled={actionKey !== null}
                      onClick={() => handleAccept(offer.offer_id)}
                    >
                      <Check size={14} aria-hidden="true" />
                      Accept Offer
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      loading={isRejecting}
                      disabled={actionKey !== null}
                      onClick={() => handleReject(offer.offer_id)}
                    >
                      <X size={14} aria-hidden="true" />
                      Reject Offer
                    </Button>
                  </div>
                ) : (
                  <>
                    <p className={styles.noteText}>
                      {effectiveStatus === 'accepted' && offer.accepted_at
                        ? `Accepted at ${formatDateTime(offer.accepted_at)} (Order: ${formatOrderStatus(offer.order_status)}).`
                        : effectiveStatus === 'rejected'
                        ? 'You rejected this offer. The order was returned to the dispatch queue.'
                        : 'This offer has expired and can no longer be accepted.'}
                    </p>
                    {(canPickUp || canDeliver) && (
                      <div className={styles.actionRow}>
                        {canPickUp && (
                          <Button
                            variant="primary"
                            size="sm"
                            loading={isPickingUp}
                            disabled={actionKey !== null}
                            onClick={() =>
                              handleOrderTransition(
                                offer,
                                'picked_up',
                                'Order picked up',
                                'Order marked as Picked Up. Customers now see your live ETA to delivery.'
                              )
                            }
                          >
                            <Truck size={14} aria-hidden="true" />
                            Mark Picked Up
                          </Button>
                        )}
                        {canDeliver && (
                          <Button
                            variant="primary"
                            size="sm"
                            loading={isDelivering}
                            disabled={actionKey !== null}
                            onClick={() =>
                              handleOrderTransition(
                                offer,
                                'delivered',
                                'Order delivered',
                                'Order marked as Delivered. Your active capacity has been released.'
                              )
                            }
                          >
                            <PackageCheck size={14} aria-hidden="true" />
                            Mark Delivered
                          </Button>
                        )}
                      </div>
                    )}
                  </>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}

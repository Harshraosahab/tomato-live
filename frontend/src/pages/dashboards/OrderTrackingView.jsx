import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { ArrowLeft, Clock, MapPin, Navigation, RefreshCw, Store, Truck } from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { fetchOrders } from '../../services/orderService';
import {
  fetchOrderTrackingSnapshot,
  subscribeToOrderTracking,
} from '../../services/trackingService';
import {
  formatDateTime,
  formatOrderStatus,
  getStatusBadgeTone,
} from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import orderingStyles from './Ordering.module.css';
import styles from './OrderTrackingView.module.css';

const CONNECTION_LABELS = {
  idle: { label: 'Not Connected', dotClass: '' },
  connecting: { label: 'Connecting…', dotClass: styles.dotConnecting },
  connected: { label: 'Connected (Live SSE)', dotClass: styles.dotConnected },
  reconnecting: { label: 'Reconnecting…', dotClass: styles.dotReconnecting },
  completed: { label: 'Order Complete', dotClass: styles.dotCompleted },
  error: { label: 'Connection Issue', dotClass: styles.dotError },
};

function createPinIcon(label, modifierClass) {
  return L.divIcon({
    className: '',
    html: `<div class="${styles.markerPin} ${modifierClass}">${label}</div>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  });
}

function appendHistoryEntryIfNew(history, nextStatus, previousStatus, timestamp) {
  const list = Array.isArray(history) ? history : [];
  const last = list[list.length - 1];
  if (last && last.new_status === nextStatus && last.previous_status === previousStatus) {
    return list;
  }
  return [
    ...list,
    {
      id: `live-${nextStatus}-${timestamp || Date.now()}`,
      previous_status: previousStatus || null,
      new_status: nextStatus,
      created_at: timestamp || new Date().toISOString(),
    },
  ];
}

export function OrderTrackingView() {
  const { orderId: routeOrderId } = useParams();
  const navigate = useNavigate();
  const { isAuthenticated, user } = useAuth();

  const [orders, setOrders] = useState([]);
  const [ordersLoading, setOrdersLoading] = useState(!routeOrderId);
  const [selectedOrderId, setSelectedOrderId] = useState(routeOrderId || '');

  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(Boolean(routeOrderId));
  const [connectionStatus, setConnectionStatus] = useState('idle');
  const [streamError, setStreamError] = useState('');
  const [lastEventAt, setLastEventAt] = useState(null);
  const [streamGeneration, setStreamGeneration] = useState(0);

  const mapElRef = useRef(null);
  const mapRef = useRef(null);
  const markersRef = useRef({ restaurant: null, destination: null, rider: null });
  const hasFitBoundsRef = useRef(false);

  // Sync URL param into selected order ID.
  useEffect(() => {
    if (routeOrderId) {
      setSelectedOrderId(routeOrderId);
      hasFitBoundsRef.current = false;
    }
  }, [routeOrderId]);

  // When opened via /dashboard/customer/tracking (no :orderId), load customer's orders to pick from.
  useEffect(() => {
    if (routeOrderId || !isAuthenticated) return undefined;
    let active = true;
    setOrdersLoading(true);
    fetchOrders({ page: 1, pageSize: 20 })
      .then((data) => {
        if (!active) return;
        const list = data.items || [];
        setOrders(list);
        if (list.length > 0 && !selectedOrderId) {
          const activeOrder = list.find(
            (o) => o.status !== 'delivered' && o.status !== 'cancelled'
          );
          setSelectedOrderId((activeOrder || list[0]).id);
        }
      })
      .catch(() => {
        if (active) setOrders([]);
      })
      .finally(() => {
        if (active) setOrdersLoading(false);
      });
    return () => {
      active = false;
    };
  }, [routeOrderId, isAuthenticated, selectedOrderId]);

  const handleOrderSelect = (event) => {
    const nextId = event.target.value;
    setSelectedOrderId(nextId);
    hasFitBoundsRef.current = false;
    if (nextId) {
      navigate(`/dashboard/customer/orders/${nextId}/track`);
    }
  };

  const handleSseEvent = useCallback((frame) => {
    const { event: eventType, data } = frame;
    if (!data || typeof data !== 'object') return;
    setLastEventAt(data.timestamp || data.snapshot_at || new Date().toISOString());

    if (eventType === 'tracking_snapshot') {
      setSnapshot(data);
      setLoading(false);
      setStreamError('');
      return;
    }

    const payload = data.payload && typeof data.payload === 'object' ? data.payload : {};

    if (eventType === 'order_status_updated') {
      setSnapshot((prev) => {
        if (!prev) return prev;
        const nextStatus = payload.order_status || prev.order_status;
        const prevStatus = payload.previous_status || prev.order_status;
        return {
          ...prev,
          order_status: nextStatus,
          external_status: payload.external_status || prev.external_status,
          assigned_rider:
            payload.assigned_rider_id && !prev.assigned_rider
              ? {
                  rider_id: payload.assigned_rider_id,
                  vehicle_type: payload.vehicle_type || 'motorcycle',
                }
              : prev.assigned_rider,
          status_history: appendHistoryEntryIfNew(
            prev.status_history,
            nextStatus,
            prevStatus,
            data.timestamp
          ),
        };
      });
      return;
    }

    if (eventType === 'rider_location_updated') {
      setSnapshot((prev) => {
        if (!prev) return prev;
        if (payload.lat == null || payload.lng == null) return prev;
        return {
          ...prev,
          location_available: Boolean(payload.location_fresh ?? true),
          rider_location: {
            ...(prev.rider_location || {}),
            ...payload,
          },
        };
      });
      return;
    }

    if (eventType === 'eta_updated') {
      setSnapshot((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          eta: payload.eta ?? (payload.estimated_minutes != null ? payload : null),
        };
      });
      return;
    }

    if (eventType === 'order_delivered' || eventType === 'order_cancelled') {
      const terminalStatus = eventType === 'order_delivered' ? 'delivered' : 'cancelled';
      const terminalExternal = eventType === 'order_delivered' ? 'DELIVERED' : 'CANCELLED';
      setSnapshot((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          order_status: payload.order_status || terminalStatus,
          external_status: payload.external_status || terminalExternal,
          is_terminal: true,
          eta: null,
          status_history: appendHistoryEntryIfNew(
            prev.status_history,
            payload.order_status || terminalStatus,
            payload.previous_status || prev.order_status,
            data.timestamp
          ),
        };
      });
    }
  }, []);

  // Open authenticated SSE subscription; tear down cleanly on unmount, order switch, or logout.
  useEffect(() => {
    if (!selectedOrderId || !isAuthenticated || !user?.id) {
      return undefined;
    }

    setLoading(true);
    setStreamError('');
    setSnapshot(null);
    hasFitBoundsRef.current = false;

    const cleanup = subscribeToOrderTracking(selectedOrderId, {
      onEvent: handleSseEvent,
      onStatusChange: (nextStatus) => {
        setConnectionStatus(nextStatus);
        if (nextStatus === 'connected' || nextStatus === 'completed') {
          setStreamError('');
        }
      },
      onError: (err) => {
        setLoading(false);
        setStreamError(err.message || 'Unable to connect to live order tracking.');
      },
    });

    return () => {
      cleanup();
    };
  }, [selectedOrderId, isAuthenticated, user?.id, streamGeneration, handleSseEvent]);

  const handleManualReconnect = useCallback(async () => {
    if (!selectedOrderId) return;
    setStreamError('');
    try {
      const fresh = await fetchOrderTrackingSnapshot(selectedOrderId);
      setSnapshot(fresh);
    } catch {
      // SSE reconnect below will report authoritative error if still failing.
    }
    setStreamGeneration((g) => g + 1);
  }, [selectedOrderId]);

  // Initialize Leaflet map once the container element mounts.
  useEffect(() => {
    if (!mapElRef.current || mapRef.current) return undefined;

    const map = L.map(mapElRef.current, {
      zoomControl: true,
      scrollWheelZoom: false,
    }).setView([12.9716, 77.5946], 13);

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 19,
    }).addTo(map);

    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
      markersRef.current = { restaurant: null, destination: null, rider: null };
    };
  }, [snapshot?.order_id]);

  // Update real markers whenever snapshot coordinates change. Never fabricate positions.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !snapshot) return;

    const bounds = [];

    const restLat = Number(snapshot.restaurant?.latitude);
    const restLng = Number(snapshot.restaurant?.longitude);
    if (!Number.isNaN(restLat) && !Number.isNaN(restLng)) {
      const pos = [restLat, restLng];
      bounds.push(pos);
      if (!markersRef.current.restaurant) {
        markersRef.current.restaurant = L.marker(pos, {
          icon: createPinIcon('R', styles.markerRestaurant),
        })
          .bindPopup(`<strong>${snapshot.restaurant.name}</strong><br/>Pickup location`)
          .addTo(map);
      } else {
        markersRef.current.restaurant.setLatLng(pos);
      }
    }

    const destLat = Number(snapshot.destination?.latitude);
    const destLng = Number(snapshot.destination?.longitude);
    if (!Number.isNaN(destLat) && !Number.isNaN(destLng)) {
      const pos = [destLat, destLng];
      bounds.push(pos);
      if (!markersRef.current.destination) {
        markersRef.current.destination = L.marker(pos, {
          icon: createPinIcon('D', styles.markerDestination),
        })
          .bindPopup(`<strong>Delivery Destination</strong><br/>${snapshot.destination.address}`)
          .addTo(map);
      } else {
        markersRef.current.destination.setLatLng(pos);
      }
    }

    const loc = snapshot.rider_location;
    const riderLat = loc?.lat != null ? Number(loc.lat) : NaN;
    const riderLng = loc?.lng != null ? Number(loc.lng) : NaN;
    if (!Number.isNaN(riderLat) && !Number.isNaN(riderLng)) {
      const pos = [riderLat, riderLng];
      bounds.push(pos);
      const isFresh = Boolean(snapshot.location_available && loc?.location_fresh !== false);
      const icon = createPinIcon('B', isFresh ? styles.markerRider : styles.markerRiderStale);
      const popupText = isFresh
        ? `<strong>Assigned Rider</strong><br/>Live GPS (${formatDateTime(loc.last_seen_at || loc.recorded_at)})`
        : `<strong>Assigned Rider (Stale GPS)</strong><br/>Last seen ${formatDateTime(loc.last_seen_at || loc.recorded_at)}`;

      if (!markersRef.current.rider) {
        markersRef.current.rider = L.marker(pos, { icon }).bindPopup(popupText).addTo(map);
      } else {
        markersRef.current.rider.setLatLng(pos);
        markersRef.current.rider.setIcon(icon);
        markersRef.current.rider.setPopupContent(popupText);
      }
    } else if (markersRef.current.rider) {
      map.removeLayer(markersRef.current.rider);
      markersRef.current.rider = null;
    }

    if (bounds.length >= 2 && !hasFitBoundsRef.current) {
      map.fitBounds(bounds, { padding: [40, 40], maxZoom: 15 });
      hasFitBoundsRef.current = true;
    } else if (bounds.length === 1 && !hasFitBoundsRef.current) {
      map.setView(bounds[0], 14);
      hasFitBoundsRef.current = true;
    }
  }, [snapshot]);

  if (!routeOrderId && ordersLoading) {
    return (
      <Card padding="md">
        <p className={orderingStyles.restDesc}>Loading your orders for tracking…</p>
      </Card>
    );
  }

  if (!routeOrderId && orders.length === 0) {
    return (
      <EmptyState
        icon={MapPin}
        title="No orders to track yet"
        description="Place an order from any open restaurant to follow live status updates, rider location, and approximate ETA."
        action={
          <Link to="/dashboard/customer/restaurants">
            <Button variant="primary" size="sm">Browse Restaurants</Button>
          </Link>
        }
      />
    );
  }

  const connMeta = CONNECTION_LABELS[connectionStatus] || CONNECTION_LABELS.idle;
  const loc = snapshot?.rider_location || null;
  const hasRealRiderCoords = loc?.lat != null && loc?.lng != null;
  const riderLocationFresh = Boolean(snapshot?.location_available && hasRealRiderCoords);
  const eta = snapshot?.eta || null;

  return (
    <>
      <div className={styles.toolbar}>
        <div className={styles.statusCluster}>
          <Link to={selectedOrderId ? `/dashboard/customer/orders/${selectedOrderId}` : '/dashboard/customer/orders'}>
            <Button variant="ghost" size="sm">
              <ArrowLeft size={14} aria-hidden="true" />
              {selectedOrderId ? 'Order Details' : 'My Orders'}
            </Button>
          </Link>
          <span className={styles.connectionPill} role="status" aria-live="polite">
            <span className={`${styles.dot} ${connMeta.dotClass}`} aria-hidden="true" />
            {connMeta.label}
          </span>
        </div>

        <div className={styles.statusCluster}>
          {!routeOrderId && orders.length > 0 && (
            <select
              className={styles.selectInput}
              aria-label="Select order to track"
              value={selectedOrderId}
              onChange={handleOrderSelect}
            >
              {orders.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.restaurant_name || 'Restaurant'} — {formatOrderStatus(o.status)} ({o.id.slice(0, 8)})
                </option>
              ))}
            </select>
          )}
          <Button
            variant="secondary"
            size="sm"
            onClick={handleManualReconnect}
            disabled={!selectedOrderId}
          >
            <RefreshCw size={14} aria-hidden="true" />
            Reconnect
          </Button>
        </div>
      </div>

      {streamError && (
        <Alert tone="danger" title="Live tracking issue">
          {streamError}
        </Alert>
      )}

      {connectionStatus === 'reconnecting' && !streamError && (
        <Alert tone="warning" title="Reconnecting to live stream">
          Connection interrupted. Attempting automatic reconnect with replay from the last received event.
        </Alert>
      )}

      {loading && !snapshot ? (
        <Card padding="md">
          <p className={orderingStyles.restDesc}>Connecting to live tracking stream…</p>
        </Card>
      ) : snapshot ? (
        <>
          {snapshot.order_status === 'delivered' && (
            <Alert tone="success" title="Order delivered">
              This order has been delivered. Live tracking has completed.
            </Alert>
          )}
          {snapshot.order_status === 'cancelled' && (
            <Alert tone="warning" title="Order cancelled">
              This order was cancelled. Live tracking has stopped.
            </Alert>
          )}

          <div className={styles.layout}>
            <div className={styles.leftColumn}>
              <Card padding="none" className={styles.mapCard}>
                <div className={styles.mapHeader}>
                  <span className={styles.mapTitle}>
                    <Navigation size={15} aria-hidden="true" />
                    Delivery Map (OpenStreetMap)
                  </span>
                  <div className={styles.statusCluster}>
                    <Badge tone={getStatusBadgeTone(snapshot.order_status)}>
                      {formatOrderStatus(snapshot.order_status)}
                    </Badge>
                    {snapshot.external_status && (
                      <Badge tone="neutral">{snapshot.external_status}</Badge>
                    )}
                  </div>
                </div>

                <div ref={mapElRef} className={styles.mapContainer} />

                <div className={styles.mapLegend}>
                  <span className={styles.legendItem}>
                    <span className={`${styles.legendDot} ${styles.legendRestaurant}`} aria-hidden="true" />
                    Restaurant (R)
                  </span>
                  <span className={styles.legendItem}>
                    <span className={`${styles.legendDot} ${styles.legendDestination}`} aria-hidden="true" />
                    Destination (D)
                  </span>
                  <span className={styles.legendItem}>
                    <span
                      className={`${styles.legendDot} ${
                        riderLocationFresh ? styles.legendRider : styles.legendRiderStale
                      }`}
                      aria-hidden="true"
                    />
                    {riderLocationFresh
                      ? 'Rider GPS (Live)'
                      : hasRealRiderCoords
                        ? 'Rider GPS (Stale)'
                        : 'Rider GPS (Unavailable)'}
                  </span>
                </div>
              </Card>

              <Card padding="md" className={orderingStyles.orderCard}>
                <div className={styles.infoRow}>
                  <h3 className={styles.sectionTitle}>Approximate ETA</h3>
                  {eta && <Badge tone="info">Estimated</Badge>}
                </div>

                {snapshot.is_terminal ? (
                  <p className={orderingStyles.restDesc}>
                    ETA is no longer active because this order is {snapshot.order_status}.
                  </p>
                ) : eta ? (
                  <div className={styles.etaHighlight}>
                    <div className={styles.etaPrimary}>
                      ~{eta.estimated_minutes} min
                    </div>
                    <div className={styles.etaMetaRow}>
                      <span>
                        <Clock size={13} aria-hidden="true" /> Est. arrival:{' '}
                        <strong>{formatDateTime(eta.estimated_arrival_at)}</strong>
                      </span>
                      <span>
                        Distance: <strong>{eta.distance_km} km</strong> (to {eta.destination_type})
                      </span>
                      <span>Avg. speed: {eta.average_speed_kmh} km/h</span>
                    </div>
                    <p className={styles.etaDisclaimer}>
                      {eta.note ||
                        'Approximate straight-line estimate using average speed (no live traffic or road routing).'}
                    </p>
                  </div>
                ) : (
                  <p className={orderingStyles.restDesc}>
                    {!snapshot.assigned_rider
                      ? 'Waiting for a delivery rider to accept this order before calculating ETA.'
                      : !hasRealRiderCoords
                        ? 'Waiting for the assigned rider to send a real GPS location update.'
                        : !riderLocationFresh
                          ? 'The rider’s last GPS update is stale (older than 60 seconds). ETA is paused until a fresh update arrives.'
                          : 'ETA is not available for the current order stage.'}
                  </p>
                )}
              </Card>
            </div>

            <div className={styles.rightColumn}>
              <Card padding="md" className={orderingStyles.orderCard}>
                <h3 className={styles.sectionTitle}>Order &amp; Parties</h3>
                <div className={styles.infoGrid}>
                  <div className={styles.infoRow}>
                    <span className={styles.infoLabel}>Order ID</span>
                    <span className={`${styles.infoValue} ${styles.mono}`}>{snapshot.order_id}</span>
                  </div>
                  <div className={styles.infoRow}>
                    <span className={styles.infoLabel}>
                      <Store size={13} aria-hidden="true" /> Restaurant
                    </span>
                    <span className={styles.infoValue}>
                      <strong>{snapshot.restaurant?.name}</strong>
                      <br />
                      <span className={orderingStyles.noteText}>{snapshot.restaurant?.address}</span>
                    </span>
                  </div>
                  <div className={styles.infoRow}>
                    <span className={styles.infoLabel}>
                      <MapPin size={13} aria-hidden="true" /> Destination
                    </span>
                    <span className={styles.infoValue}>{snapshot.destination?.address}</span>
                  </div>
                  <div className={styles.infoRow}>
                    <span className={styles.infoLabel}>
                      <Truck size={13} aria-hidden="true" /> Assigned Rider
                    </span>
                    <span className={styles.infoValue}>
                      {snapshot.assigned_rider ? (
                        <>
                          {formatOrderStatus(snapshot.assigned_rider.vehicle_type)} rider
                          <br />
                          <span className={styles.mono}>
                            ID: {String(snapshot.assigned_rider.rider_id).slice(0, 8)}
                          </span>
                        </>
                      ) : (
                        'Not assigned yet'
                      )}
                    </span>
                  </div>
                  <div className={styles.infoRow}>
                    <span className={styles.infoLabel}>Last Rider GPS</span>
                    <span className={styles.infoValue}>
                      {hasRealRiderCoords ? (
                        <>
                          {formatDateTime(loc.last_seen_at || loc.recorded_at)}
                          <br />
                          <Badge tone={riderLocationFresh ? 'success' : 'neutral'}>
                            {riderLocationFresh ? 'Fresh' : 'Stale (>60s)'}
                          </Badge>
                        </>
                      ) : (
                        'Unavailable'
                      )}
                    </span>
                  </div>
                  <div className={styles.infoRow}>
                    <span className={styles.infoLabel}>Last Stream Update</span>
                    <span className={styles.infoValue}>
                      {lastEventAt ? formatDateTime(lastEventAt) : formatDateTime(snapshot.snapshot_at)}
                    </span>
                  </div>
                </div>
              </Card>

              <Card padding="md" className={orderingStyles.orderCard}>
                <h3 className={styles.sectionTitle}>Order Progress Timeline</h3>
                {snapshot.status_history && snapshot.status_history.length > 0 ? (
                  <ul className={orderingStyles.timeline}>
                    {snapshot.status_history.map((entry) => (
                      <li key={entry.id} className={orderingStyles.timelineStep}>
                        <span className={orderingStyles.timelineDot} aria-hidden="true" />
                        <div className={orderingStyles.timelineContent}>
                          <span className={orderingStyles.timelineTitle}>
                            {entry.previous_status
                              ? `${formatOrderStatus(entry.previous_status)} → ${formatOrderStatus(
                                  entry.new_status
                                )}`
                              : `Order Created (${formatOrderStatus(entry.new_status)})`}
                          </span>
                          <span className={orderingStyles.timelineMeta}>
                            {formatDateTime(entry.created_at)}
                          </span>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className={orderingStyles.restDesc}>No status history entries yet.</p>
                )}
              </Card>
            </div>
          </div>
        </>
      ) : null}
    </>
  );
}

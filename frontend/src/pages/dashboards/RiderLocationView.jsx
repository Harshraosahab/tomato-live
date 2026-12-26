import { useCallback, useEffect, useRef, useState } from 'react';
import { Navigation, RefreshCw, Square } from 'lucide-react';
import {
  fetchMyRiderStatus,
  submitRiderLocation,
  updateMyRiderAvailability,
} from '../../services/riderService';
import { formatDateTime } from '../../utils/formatters';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import styles from './Ordering.module.css';

const SEND_INTERVAL_MS = 5000;

export function RiderLocationView() {
  const [riderStatus, setRiderStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [availabilityLoading, setAvailabilityLoading] = useState(false);

  const [sharing, setSharing] = useState(false);
  const [permissionState, setPermissionState] = useState(() =>
    typeof navigator !== 'undefined' && navigator.geolocation ? 'prompt' : 'unsupported'
  );
  const [lastUpdateAt, setLastUpdateAt] = useState(null);
  const [lastCoords, setLastCoords] = useState(null);
  const [gpsError, setGpsError] = useState('');
  const [sendError, setSendError] = useState('');

  const watchIdRef = useRef(null);
  const lastSentAtRef = useRef(0);
  const inFlightRef = useRef(false);
  const riderIdRef = useRef(null);
  const presenceExpiryTimerRef = useRef(null);

  const clearPresenceExpiryTimer = useCallback(() => {
    if (presenceExpiryTimerRef.current !== null) {
      window.clearTimeout(presenceExpiryTimerRef.current);
      presenceExpiryTimerRef.current = null;
    }
  }, []);

  const schedulePresenceExpiry = useCallback(
    (isOnline, staleAfterSeconds, ageSeconds = 0) => {
      clearPresenceExpiryTimer();
      if (!isOnline || typeof staleAfterSeconds !== 'number' || staleAfterSeconds <= 0) {
        return;
      }
      const remainingMs = Math.max(0, (staleAfterSeconds - Math.max(0, ageSeconds || 0)) * 1000);
      presenceExpiryTimerRef.current = window.setTimeout(() => {
        setRiderStatus((prev) =>
          prev
            ? {
                ...prev,
                presence_status: 'offline',
                location_fresh: false,
                is_online: false,
              }
            : prev
        );
      }, remainingMs + 250);
    },
    [clearPresenceExpiryTimer]
  );

  const loadStatus = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      const data = await fetchMyRiderStatus();
      setRiderStatus(data);
      riderIdRef.current = data.profile?.id || null;
      schedulePresenceExpiry(
        data.is_online,
        data.stale_after_seconds,
        data.latest_location?.age_seconds ?? 0
      );
      if (data.last_seen_at) setLastUpdateAt(data.last_seen_at);
      if (data.latest_location?.lat != null && data.latest_location?.lng != null) {
        setLastCoords({
          lat: data.latest_location.lat,
          lng: data.latest_location.lng,
          accuracy: data.latest_location.accuracy,
          heading: data.latest_location.heading,
          speed: data.latest_location.speed,
        });
      }
    } catch (err) {
      setLoadError(err.message || 'Unable to load rider profile and presence status.');
    } finally {
      setLoading(false);
    }
  }, [schedulePresenceExpiry]);

  useEffect(() => {
    loadStatus();
    const handleStatusChanged = () => loadStatus();
    window.addEventListener('tomato:rider-status-changed', handleStatusChanged);
    return () => window.removeEventListener('tomato:rider-status-changed', handleStatusChanged);
  }, [loadStatus]);

  // Reflect Permissions API state where supported by the browser.
  useEffect(() => {
    if (typeof navigator === 'undefined' || !navigator.permissions?.query) return undefined;
    let statusObj = null;
    let active = true;

    navigator.permissions
      .query({ name: 'geolocation' })
      .then((res) => {
        if (!active) return;
        statusObj = res;
        setPermissionState(res.state);
        res.onchange = () => {
          if (active) setPermissionState(res.state);
        };
      })
      .catch(() => {});

    return () => {
      active = false;
      if (statusObj) statusObj.onchange = null;
    };
  }, []);

  const stopSharing = useCallback(() => {
    if (watchIdRef.current !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      navigator.geolocation.clearWatch(watchIdRef.current);
    }
    watchIdRef.current = null;
    setSharing(false);
  }, []);

  // Ensure GPS watch and presence expiry timer stop cleanly on unmount / logout.
  useEffect(() => {
    return () => {
      stopSharing();
      clearPresenceExpiryTimer();
    };
  }, [stopSharing, clearPresenceExpiryTimer]);

  const sendCoords = useCallback(async (position) => {
    const riderId = riderIdRef.current;
    if (!riderId || inFlightRef.current) return;

    const nowMs = Date.now();
    if (nowMs - lastSentAtRef.current < SEND_INTERVAL_MS) return;

    const coords = {
      lat: position.coords.latitude,
      lng: position.coords.longitude,
      accuracy:
        typeof position.coords.accuracy === 'number' ? position.coords.accuracy : undefined,
      heading:
        typeof position.coords.heading === 'number' && !Number.isNaN(position.coords.heading)
          ? position.coords.heading
          : undefined,
      speed:
        typeof position.coords.speed === 'number' && !Number.isNaN(position.coords.speed)
          ? position.coords.speed
          : undefined,
    };

    inFlightRef.current = true;
    lastSentAtRef.current = nowMs;
    setSendError('');

    try {
      const updated = await submitRiderLocation(riderId, coords);
      setLastUpdateAt(updated.last_seen_at);
      setLastCoords({
        lat: updated.lat,
        lng: updated.lng,
        accuracy: updated.accuracy,
        heading: updated.heading,
        speed: updated.speed,
      });
      setRiderStatus((prev) =>
        prev
          ? {
              ...prev,
              presence_status: updated.presence_status,
              location_fresh: updated.location_fresh,
              is_online: updated.is_online,
              last_seen_at: updated.last_seen_at,
              latest_location: {
                ...(prev.latest_location || {}),
                lat: updated.lat,
                lng: updated.lng,
                age_seconds: 0,
                is_stale: false,
                location_fresh: true,
                presence_status: updated.presence_status,
              },
              profile: {
                ...prev.profile,
                availability_status: updated.availability_status,
              },
            }
          : prev
      );
      schedulePresenceExpiry(updated.is_online, updated.stale_after_seconds, 0);
    } catch (err) {
      setSendError(err.message || 'Failed to send location update to the server.');
    } finally {
      inFlightRef.current = false;
    }
  }, [schedulePresenceExpiry]);

  const startSharing = () => {
    setGpsError('');
    setSendError('');

    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setPermissionState('unsupported');
      setGpsError('Geolocation is not supported by this browser.');
      return;
    }

    if (!riderIdRef.current) {
      setGpsError('Rider profile is not loaded yet.');
      return;
    }

    // Allow the very first reading to send immediately.
    lastSentAtRef.current = 0;
    setSharing(true);

    const id = navigator.geolocation.watchPosition(
      (position) => {
        setPermissionState('granted');
        setGpsError('');
        sendCoords(position);
      },
      (err) => {
        if (err.code === err.PERMISSION_DENIED) {
          setPermissionState('denied');
          setGpsError(
            'Location permission was denied. Enable location access in your browser settings to share live GPS updates.'
          );
          stopSharing();
        } else if (err.code === err.POSITION_UNAVAILABLE) {
          setGpsError('GPS position is currently unavailable on this device.');
        } else if (err.code === err.TIMEOUT) {
          setGpsError('Timed out waiting for a GPS reading. Will keep listening...');
        } else {
          setGpsError('Unable to read your device location.');
        }
      },
      {
        enableHighAccuracy: true,
        maximumAge: 3000,
        timeout: 10000,
      }
    );

    watchIdRef.current = id;
  };

  const handleToggleAvailability = async (nextStatus) => {
    if (availabilityLoading) return;
    setAvailabilityLoading(true);
    setSendError('');
    try {
      const updatedProfile = await updateMyRiderAvailability(nextStatus);
      setRiderStatus((prev) =>
        prev
          ? {
              ...prev,
              // Delivery availability is strictly independent of GPS presence (`is_online`).
              profile: updatedProfile,
            }
          : prev
      );
    } catch (err) {
      setSendError(err.message || 'Unable to update availability.');
    } finally {
      setAvailabilityLoading(false);
    }
  };

  if (loading) {
    return (
      <Card padding="md">
        <p className={styles.restDesc}>Loading rider presence status...</p>
      </Card>
    );
  }

  if (loadError || !riderStatus) {
    return (
      <>
        <Alert tone="danger" title="Rider profile unavailable">
          {loadError || 'Unable to load rider details.'}
        </Alert>
        <Button variant="secondary" size="sm" onClick={loadStatus}>
          <RefreshCw size={14} aria-hidden="true" />
          Retry
        </Button>
      </>
    );
  }

  const availability = riderStatus.profile.availability_status;
  const permissionTone =
    permissionState === 'granted'
      ? 'success'
      : permissionState === 'denied' || permissionState === 'unsupported'
      ? 'danger'
      : 'neutral';

  return (
    <>
      <Card padding="md" className={styles.orderCard}>
        <div className={styles.orderHeader}>
          <div>
            <h2 className={styles.restName}>Live GPS Presence</h2>
            <p className={styles.orderId}>Rider Profile ID: {riderStatus.profile.id}</p>
          </div>
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <Badge tone={riderStatus.is_online ? 'success' : 'neutral'}>
              Presence: {riderStatus.is_online ? 'Online' : 'Offline'}
            </Badge>
            <Badge tone={availability === 'available' ? 'success' : availability === 'busy' ? 'warning' : 'neutral'}>
              Availability: {availability}
            </Badge>
            <Badge tone={permissionTone}>GPS: {permissionState}</Badge>
          </div>
        </div>

        <p className={styles.noteText}>
          <strong>Presence</strong> (Online/Offline) is derived strictly from your GPS
          last-seen timestamp (&le;{riderStatus.stale_after_seconds}s).{' '}
          <strong>Delivery availability</strong> (available/busy/offline) is independent:
          GPS pings refresh presence to Online without changing an explicitly offline or
          busy availability status.
        </p>

        {gpsError && (
          <Alert tone="warning" title="Browser GPS notice">
            {gpsError}
          </Alert>
        )}

        {sendError && (
          <Alert tone="danger" title="Location update failed">
            {sendError}
          </Alert>
        )}

        <div className={styles.actionRow}>
          {sharing ? (
            <Button variant="secondary" size="sm" onClick={stopSharing}>
              <Square size={14} aria-hidden="true" />
              Stop Location Sharing
            </Button>
          ) : (
            <Button
              variant="primary"
              size="sm"
              disabled={permissionState === 'unsupported'}
              onClick={startSharing}
            >
              <Navigation size={14} aria-hidden="true" />
              Start Location Sharing
            </Button>
          )}

          {availability === 'offline' ? (
            <Button
              variant="soft"
              size="sm"
              loading={availabilityLoading}
              disabled={availabilityLoading}
              onClick={() => handleToggleAvailability('available')}
            >
              Set Available
            </Button>
          ) : availability === 'available' ? (
            <Button
              variant="secondary"
              size="sm"
              loading={availabilityLoading}
              disabled={availabilityLoading}
              onClick={() => handleToggleAvailability('offline')}
            >
              Set Offline
            </Button>
          ) : null}

          <Button variant="ghost" size="sm" onClick={loadStatus}>
            <RefreshCw size={14} aria-hidden="true" />
            Refresh Status
          </Button>
        </div>
      </Card>

      <Card padding="md" className={styles.orderCard}>
        <h3 className={styles.restName}>Last Recorded GPS Reading</h3>
        <div className={styles.orderMetaRow}>
          <span>
            Last update: <strong>{formatDateTime(lastUpdateAt)}</strong>
          </span>
          <span>
            Location freshness:{' '}
            <strong>{riderStatus.location_fresh ? 'Fresh' : 'Stale / None'}</strong>
          </span>
        </div>

        {lastCoords ? (
          <div className={styles.orderMetaRow}>
            <span>Latitude: <strong>{Number(lastCoords.lat).toFixed(6)}</strong></span>
            <span>Longitude: <strong>{Number(lastCoords.lng).toFixed(6)}</strong></span>
            {lastCoords.accuracy != null && (
              <span>Accuracy: {Number(lastCoords.accuracy).toFixed(1)} m</span>
            )}
            {lastCoords.heading != null && (
              <span>Heading: {Number(lastCoords.heading).toFixed(0)}°</span>
            )}
            {lastCoords.speed != null && (
              <span>Speed: {Number(lastCoords.speed).toFixed(1)} m/s</span>
            )}
          </div>
        ) : (
          <p className={styles.restDesc}>
            No real GPS location has been reported yet. Click{' '}
            <strong>Start Location Sharing</strong> to request browser geolocation
            permission. No mock coordinates are displayed.
          </p>
        )}
      </Card>
    </>
  );
}

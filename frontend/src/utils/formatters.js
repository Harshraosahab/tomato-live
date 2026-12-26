export function formatCurrency(value) {
  const num = Number(value);
  if (Number.isNaN(num)) return '₹0.00';
  return `₹${num.toFixed(2)}`;
}

const STATUS_LABELS = {
  ready_for_pickup: 'Ready for Pickup',
  picked_up: 'Picked Up',
  in_transit: 'In Transit',
};

export function formatOrderStatus(status) {
  if (!status) return 'Unknown';
  const key = String(status).toLowerCase();
  if (STATUS_LABELS[key]) return STATUS_LABELS[key];
  return String(status)
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function getStatusBadgeTone(status) {
  switch (String(status || '').toLowerCase()) {
    case 'confirmed':
    case 'preparing':
      return 'info';
    case 'ready_for_pickup':
    case 'delivered':
      return 'success';
    case 'cancelled':
      return 'danger';
    case 'pending':
    case 'assigned':
    case 'picked_up':
    case 'in_transit':
    default:
      return 'warning';
  }
}

export function getPaymentBadgeTone(status) {
  switch (String(status || '').toLowerCase()) {
    case 'successful':
      return 'success';
    case 'failed':
      return 'danger';
    case 'refunded':
      return 'info';
    case 'pending':
    default:
      return 'warning';
  }
}

export function getOfferBadgeTone(status) {
  switch (String(status || '').toLowerCase()) {
    case 'accepted':
      return 'success';
    case 'pending':
      return 'info';
    case 'rejected':
    case 'cancelled':
      return 'danger';
    case 'expired':
    default:
      return 'neutral';
  }
}

export function formatDateTime(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString();
}

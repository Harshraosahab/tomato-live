import apiClient from './apiClient';
import { RIDERS_API_BASE_URL } from '../utils/constants';

export async function fetchMyRiderStatus() {
  const response = await apiClient.get(`${RIDERS_API_BASE_URL}/me`);
  return response.data;
}

export async function updateMyRiderAvailability(availabilityStatus) {
  const response = await apiClient.patch(`${RIDERS_API_BASE_URL}/me/availability`, {
    availability_status: availabilityStatus,
  });
  return response.data;
}

export async function submitRiderLocation(riderId, coords) {
  const payload = {
    lat: coords.lat,
    lng: coords.lng,
  };
  if (typeof coords.accuracy === 'number' && !Number.isNaN(coords.accuracy)) {
    payload.accuracy = coords.accuracy;
  }
  if (typeof coords.heading === 'number' && !Number.isNaN(coords.heading)) {
    payload.heading = coords.heading;
  }
  if (typeof coords.speed === 'number' && !Number.isNaN(coords.speed)) {
    payload.speed = coords.speed;
  }

  const response = await apiClient.post(
    `${RIDERS_API_BASE_URL}/${riderId}/location`,
    payload
  );
  return response.data;
}

export async function fetchRiderOffers(riderId) {
  const response = await apiClient.get(`${RIDERS_API_BASE_URL}/${riderId}/offers`);
  return response.data;
}

export async function acceptRiderOffer(riderId, offerId) {
  const response = await apiClient.post(
    `${RIDERS_API_BASE_URL}/${riderId}/offers/${offerId}/accept`
  );
  return response.data;
}

export async function rejectRiderOffer(riderId, offerId) {
  const response = await apiClient.post(
    `${RIDERS_API_BASE_URL}/${riderId}/offers/${offerId}/reject`
  );
  return response.data;
}

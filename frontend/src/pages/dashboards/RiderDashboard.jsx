import {
  Bike,
  CheckCircle2,
  LayoutDashboard,
  Map,
  Navigation,
} from 'lucide-react';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { EmptyState } from '../../components/ui/EmptyState';
import { RiderLocationView } from './RiderLocationView';
import { RiderOffersView } from './RiderOffersView';

const NAV_ITEMS = [
  { label: 'Overview', to: '/dashboard/rider', icon: LayoutDashboard, end: true },
  { label: 'Location Updates', to: '/dashboard/rider/location', icon: Navigation },
  { label: 'Dispatch Offers', to: '/dashboard/rider/offers', icon: Bike },
  { label: 'Active Route', to: '/dashboard/rider/route', icon: Map },
  { label: 'Completed Drops', to: '/dashboard/rider/history', icon: CheckCircle2 },
];

const SECTIONS = {
  overview: {
    title: 'Rider Dashboard',
    subtitle: 'Availability controls and live Redis GEO GPS location sharing.',
  },
  location: {
    title: 'Location Updates',
    subtitle: 'Stream real browser GPS coordinates to Redis GEO (~every 5 seconds).',
  },
  offers: {
    title: 'Dispatch Offers',
    subtitle: 'Accept or reject incoming 30-second delivery offers from the background dispatch worker.',
  },
  route: {
    title: 'Active Route',
    subtitle: 'Turn-by-turn delivery view built with Leaflet and OpenStreetMap.',
    icon: Map,
    emptyTitle: 'Live route tracking not active yet',
    emptyDescription:
      'WebSocket/SSE broadcasting and ETA calculation will be implemented in upcoming parts.',
  },
  history: {
    title: 'Completed Deliveries',
    subtitle: 'Archive of completed drop-offs and handoff timestamps.',
    icon: CheckCircle2,
    emptyTitle: 'No completed deliveries',
    emptyDescription:
      'Historical delivery logs will populate once order fulfillment workflows are built.',
  },
};

export function RiderDashboard({ section = 'overview' }) {
  const view = SECTIONS[section] || SECTIONS.overview;
  const showLocation = section === 'overview' || section === 'location';
  const showOffers = section === 'overview' || section === 'offers';

  return (
    <DashboardLayout
      roleLabel="Rider"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={NAV_ITEMS}
    >
      {showLocation && (
        <>
          <Alert tone="info" title="Live GPS & background dispatch active (Parts 6–7)">
            Location updates persist to Redis GEO (`riders:geo`) and PostgreSQL
            (`rider_locations`). Ready orders are queued via Redis Streams (`dispatch:jobs`)
            to the standalone dispatch worker.
          </Alert>
          <RiderLocationView />
        </>
      )}
      {showOffers && (
        <>
          {section === 'overview' && (
            <h2 style={{ fontSize: 18, fontWeight: 700, marginTop: 8 }}>
              Incoming Delivery Offers
            </h2>
          )}
          <RiderOffersView />
        </>
      )}
      {!showLocation && !showOffers && (
        <EmptyState
          icon={view.icon}
          title={view.emptyTitle}
          description={view.emptyDescription}
        />
      )}
    </DashboardLayout>
  );
}

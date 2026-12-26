import {
  Bike,
  CheckCircle2,
  Layers,
  LayoutDashboard,
  Map,
  Navigation,
} from 'lucide-react';
import { DashboardLayout } from '../../layouts/DashboardLayout';
import { Alert } from '../../components/ui/Alert';
import { EmptyState } from '../../components/ui/EmptyState';
import { RiderLocationView } from './RiderLocationView';
import { RiderOffersView } from './RiderOffersView';
import { RiderBatchesView } from './RiderBatchesView';

const NAV_ITEMS = [
  { label: 'Overview', to: '/dashboard/rider', icon: LayoutDashboard, end: true },
  { label: 'Location Updates', to: '/dashboard/rider/location', icon: Navigation },
  { label: 'Dispatch Offers', to: '/dashboard/rider/offers', icon: Bike },
  { label: 'Active Batches', to: '/dashboard/rider/batches', icon: Layers },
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
  batches: {
    title: 'Active Batches',
    subtitle: 'Multi-order delivery routes with pickup-before-delivery stop sequencing.',
  },
  route: {
    title: 'Active Route',
    subtitle: 'Assigned delivery route and stop sequence.',
    icon: Map,
    emptyTitle: 'No standalone rider route map',
    emptyDescription:
      'View assigned stop sequences under Active Batches and live customer-facing maps under Order Tracking.',
  },
  history: {
    title: 'Completed Deliveries',
    subtitle: 'Archive of completed drop-offs and handoff timestamps.',
    icon: CheckCircle2,
    emptyTitle: 'Delivery history unavailable',
    emptyDescription:
      'A standalone completed-deliveries archive is not exposed in this workspace.',
  },
};

export function RiderDashboard({ section = 'overview' }) {
  const view = SECTIONS[section] || SECTIONS.overview;
  const showLocation = section === 'overview' || section === 'location';
  const showOffers = section === 'overview' || section === 'offers';
  const showBatches = section === 'overview' || section === 'batches';

  return (
    <DashboardLayout
      roleLabel="Rider"
      pageTitle={view.title}
      pageSubtitle={view.subtitle}
      navItems={NAV_ITEMS}
    >
      {showLocation && (
        <>
          <Alert tone="info" title="Live GPS & background dispatch">
            Location updates persist to Redis GEO (<code>riders:geo</code>) and PostgreSQL
            (<code>rider_locations</code>). Ready orders are queued via Redis Streams (<code>dispatch:jobs</code>)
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
      {showBatches && (
        <>
          {section === 'overview' && (
            <h2 style={{ fontSize: 18, fontWeight: 700, marginTop: 8 }}>
              Delivery Batches
            </h2>
          )}
          <RiderBatchesView />
        </>
      )}
      {!showLocation && !showOffers && !showBatches && (
        <EmptyState
          icon={view.icon}
          title={view.emptyTitle}
          description={view.emptyDescription}
        />
      )}
    </DashboardLayout>
  );
}

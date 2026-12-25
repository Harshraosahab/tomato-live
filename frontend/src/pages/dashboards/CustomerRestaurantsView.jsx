import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { MapPin, RefreshCw, Search, Store } from 'lucide-react';
import { fetchOpenRestaurants } from '../../services/orderService';
import { Alert } from '../../components/ui/Alert';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import styles from './Ordering.module.css';

export function CustomerRestaurantsView() {
  const [restaurants, setRestaurants] = useState([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [total, setTotal] = useState(0);
  const [searchInput, setSearchInput] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadRestaurants = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await fetchOpenRestaurants({
        page,
        pageSize: 12,
        q: appliedSearch,
      });
      setRestaurants(data.items || []);
      setTotal(data.total || 0);
      setTotalPages(data.total_pages || 0);
    } catch (err) {
      setError(err.message || 'Unable to load restaurants.');
    } finally {
      setLoading(false);
    }
  }, [page, appliedSearch]);

  useEffect(() => {
    loadRestaurants();
  }, [loadRestaurants]);

  const handleSearch = (event) => {
    event.preventDefault();
    setPage(1);
    setAppliedSearch(searchInput);
  };

  return (
    <>
      <div className={styles.toolbar}>
        <form onSubmit={handleSearch} className={styles.searchForm}>
          <input
            type="search"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search open restaurants..."
            className={styles.searchInput}
            aria-label="Search open restaurants"
          />
          <Button type="submit" variant="secondary" size="sm">
            <Search size={14} aria-hidden="true" />
            Search
          </Button>
        </form>
        <Button variant="ghost" size="sm" onClick={loadRestaurants} disabled={loading}>
          <RefreshCw size={14} aria-hidden="true" />
          Refresh
        </Button>
      </div>

      {error && (
        <Alert tone="danger" title="Could not fetch restaurants">
          {error}
        </Alert>
      )}

      {loading ? (
        <Card padding="md">
          <p className={styles.restDesc}>Loading open restaurants...</p>
        </Card>
      ) : restaurants.length === 0 ? (
        <EmptyState
          icon={Store}
          plannedLabel="Live Catalog"
          title="No open restaurants available"
          description={
            appliedSearch
              ? `No open restaurants matched "${appliedSearch}". Try clearing your search.`
              : 'No restaurants are currently marked open in the database. Once an open restaurant is added, it will appear here automatically.'
          }
        />
      ) : (
        <>
          <div className={styles.grid}>
            {restaurants.map((rest) => (
              <Card key={rest.id} padding="md" className={styles.restCard}>
                <div className={styles.restHead}>
                  <h3 className={styles.restName}>{rest.name}</h3>
                  <Badge tone="success">Open</Badge>
                </div>
                {rest.description && <p className={styles.restDesc}>{rest.description}</p>}
                <p className={styles.restAddress}>
                  <MapPin size={14} aria-hidden="true" />
                  <span>{rest.address}</span>
                </p>
                <div className={styles.cardFooter}>
                  <span className={styles.noteText}>Live menu available</span>
                  <Link to={`/dashboard/customer/restaurants/${rest.id}`}>
                    <Button variant="primary" size="sm">
                      View Menu
                    </Button>
                  </Link>
                </div>
              </Card>
            ))}
          </div>

          {totalPages > 1 && (
            <div className={styles.paginationRow}>
              <span>
                Showing page {page} of {totalPages} ({total} restaurants)
              </span>
              <div className={styles.qtyControls}>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => p - 1)}
                >
                  Previous
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </>
  );
}

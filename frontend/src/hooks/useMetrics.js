import { useState, useEffect } from 'react';
import axios from 'axios';

const useMetrics = () => {
  const [metrics, setMetrics] = useState({
    accuracy: 0,
    latency: 0,
    cost: 0,
  });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchMetrics = async () => {
      try {
        const response = await axios.get('/api/metrics');
        setMetrics(response.data);
      } catch (error) {
        console.error('Failed to fetch metrics:', error);
      } finally {
        setLoading(false);
      }
    };

    fetchMetrics();
  }, []);

  return { metrics, loading };
};

export default useMetrics;
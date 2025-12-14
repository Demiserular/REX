import React, { useEffect, useState } from 'react';
import axios from 'axios';
import {
  LineChart,
  Line,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  Legend,
  ResponsiveContainer,
  CartesianGrid
} from 'recharts';
import { useAppStore } from '../store/appStore';
import { BarChart2, Activity, Clock, Zap } from 'lucide-react';

const MetricsPanel = () => {
  const metrics = useAppStore(state => state.metrics);
  const updateMetrics = useAppStore(state => state.updateMetrics);
  const [latencyHistory, setLatencyHistory] = useState([]);
  const [throughputHistory, setThroughputHistory] = useState([]);

  useEffect(() => {
    let cancelled = false;

    const fetchMetrics = async () => {
      try {
        const { data } = await axios.get('/api/metrics');
        if (!cancelled) {
          updateMetrics(data);
        }
      } catch (error) {
        console.warn('Failed to fetch metrics', error);
      }
    };

    fetchMetrics();
    const interval = setInterval(fetchMetrics, 5000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [updateMetrics]);

  // Update history every second
  useEffect(() => {
    const interval = setInterval(() => {
      setLatencyHistory(prev => [
        ...prev.slice(-59), // Keep last 60 seconds
        {
          timestamp: new Date().toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' }),
          p95: metrics.p95Latency,
          p50: metrics.p50Latency
        }
      ]);

      setThroughputHistory(prev => [
        ...prev.slice(-59),
        {
          timestamp: new Date().toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' }),
          qps: metrics.queriesPerSecond
        }
      ]);
    }, 1000);

    return () => clearInterval(interval);
  }, [metrics]);

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
      {/* Latency Chart */}
      <div className="card bg-base-100 shadow-xl border border-base-200">
        <div className="card-body p-4">
          <div className="flex items-center gap-2 mb-4">
            <div className="p-2 bg-primary/10 rounded-lg text-primary">
              <Clock size={20} />
            </div>
            <h2 className="card-title text-lg">Latency (ms)</h2>
          </div>
          <div className="h-[200px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={latencyHistory}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.1} />
                <XAxis dataKey="timestamp" tick={{fontSize: 10}} tickLine={false} axisLine={false} />
                <YAxis tick={{fontSize: 10}} tickLine={false} axisLine={false} />
                <Tooltip 
                  contentStyle={{ backgroundColor: 'rgba(255, 255, 255, 0.9)', borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)' }}
                  itemStyle={{ fontSize: '12px' }}
                />
                <Legend wrapperStyle={{ fontSize: '12px' }} />
                <Line
                  type="monotone"
                  dataKey="p95"
                  stroke="#8884d8"
                  strokeWidth={2}
                  dot={false}
                  name="P95"
                />
                <Line
                  type="monotone"
                  dataKey="p50"
                  stroke="#82ca9d"
                  strokeWidth={2}
                  dot={false}
                  name="P50"
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Throughput Chart */}
      <div className="card bg-base-100 shadow-xl border border-base-200">
        <div className="card-body p-4">
          <div className="flex items-center gap-2 mb-4">
            <div className="p-2 bg-secondary/10 rounded-lg text-secondary">
              <Zap size={20} />
            </div>
            <h2 className="card-title text-lg">Queries per Second</h2>
          </div>
          <div className="h-[200px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={throughputHistory}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.1} />
                <XAxis dataKey="timestamp" tick={{fontSize: 10}} tickLine={false} axisLine={false} />
                <YAxis tick={{fontSize: 10}} tickLine={false} axisLine={false} />
                <Tooltip 
                  contentStyle={{ backgroundColor: 'rgba(255, 255, 255, 0.9)', borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)' }}
                  itemStyle={{ fontSize: '12px' }}
                />
                <Line
                  type="monotone"
                  dataKey="qps"
                  stroke="#ffc658"
                  strokeWidth={2}
                  dot={false}
                  name="QPS"
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Cost & Token Stats */}
      <div className="md:col-span-2 grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="stats shadow-lg bg-base-100 border border-base-200">
          <div className="stat">
            <div className="stat-figure text-primary">
              <Activity size={24} />
            </div>
            <div className="stat-title text-xs uppercase tracking-wider">Cumulative Cost</div>
            <div className="stat-value text-primary text-2xl">
              ${metrics.cumulativeCost.toFixed(2)}
            </div>
            <div className="stat-desc">Total spend this session</div>
          </div>
        </div>
        
        <div className="stats shadow-lg bg-base-100 border border-base-200">
          <div className="stat">
            <div className="stat-figure text-secondary">
              <BarChart2 size={24} />
            </div>
            <div className="stat-title text-xs uppercase tracking-wider">Tokens/Min</div>
            <div className="stat-value text-secondary text-2xl">
              {metrics.tokensPerMin.toLocaleString()}
            </div>
            <div className="stat-desc">Throughput rate</div>
          </div>
        </div>

        <div className="stats shadow-lg bg-base-100 border border-base-200">
          <div className="stat">
            <div className="stat-figure text-accent">
              <Clock size={24} />
            </div>
            <div className="stat-title text-xs uppercase tracking-wider">Weighted P95</div>
            <div className="stat-value text-accent text-2xl">
              {metrics.weighted_p95_ms ? metrics.weighted_p95_ms.toFixed(0) : '—'}
            </div>
            <div className="stat-desc">Milliseconds</div>
          </div>
        </div>
      </div>

      {/* Model Performance Heatmap */}
      <ModelHeatmap />
    </div>
  );
};

const ModelHeatmap = () => {
  // Placeholder for model × query_type performance matrix
  // Color cells by success rate
  return (
    <div className="card bg-white shadow-lg rounded-lg">
      <div className="card-body">
        <h2 className="card-title">Model Performance Heatmap</h2>
        <p>Model vs Query Type success rates</p>
        {/* TODO: Implement heatmap with performance data */}
      </div>
    </div>
  );
};

export default MetricsPanel;
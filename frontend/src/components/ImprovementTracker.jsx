import React from 'react';
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';
import { useAppStore } from '../store/appStore';
import { TrendingUp, GitCommit, RotateCcw, Eye, CheckCircle, XCircle } from 'lucide-react';

const ImprovementTracker = () => {
  const history = useAppStore(state => state.improvementHistory);

  // Format for chart
  const chartData = history.map((cycle, idx) => ({
    cycle: idx,
    accuracy: cycle.accuracy_after * 100,
    improvement: ((cycle.accuracy_after - cycle.accuracy_before) * 100).toFixed(1)
  }));

  const viewDetails = (cycle) => {
    // TODO: Show detailed cycle information
    console.log('Viewing details for cycle:', cycle);
  };

  const rollback = (version) => {
    // TODO: Implement rollback functionality
    console.log('Rolling back to version:', version);
  };

  return (
    <div className="card bg-base-100 shadow-xl border border-base-200">
      <div className="card-body p-6">
        <div className="flex items-center gap-3 mb-6">
          <div className="p-3 bg-success/10 rounded-full text-success">
            <TrendingUp size={24} />
          </div>
          <div>
            <h2 className="card-title text-xl font-bold">Self-Improvement History</h2>
            <p className="text-xs text-base-content/60">Automated optimization cycles</p>
          </div>
        </div>

        {/* Accuracy Progression Chart */}
        <div className="mb-8 h-[300px] w-full bg-base-50/50 rounded-xl p-4 border border-base-100">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" opacity={0.1} />
              <XAxis 
                dataKey="cycle" 
                label={{ value: "Improvement Cycle", position: "insideBottom", offset: -5, fontSize: 12 }} 
                tick={{fontSize: 10}}
                tickLine={false}
                axisLine={false}
              />
              <YAxis 
                label={{ value: "Accuracy (%)", angle: -90, position: "insideLeft", fontSize: 12 }} 
                tick={{fontSize: 10}}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip 
                contentStyle={{ backgroundColor: 'rgba(255, 255, 255, 0.9)', borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)' }}
              />
              <Line
                type="monotone"
                dataKey="accuracy"
                stroke="#10b981"
                strokeWidth={3}
                dot={{ r: 4, fill: '#10b981', strokeWidth: 2, stroke: '#fff' }}
                activeDot={{ r: 6 }}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>

        {/* Cycle Details Table */}
        <div className="overflow-x-auto">
          <table className="table table-sm w-full">
            <thead>
              <tr className="bg-base-200/50 text-base-content/70">
                <th className="rounded-l-lg">Cycle</th>
                <th>Version</th>
                <th>Accuracy Before</th>
                <th>Accuracy After</th>
                <th>Δ Improvement</th>
                <th>Status</th>
                <th className="rounded-r-lg text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {history.length === 0 ? (
                <tr>
                  <td colSpan="7" className="text-center py-8 text-base-content/40">
                    No improvement cycles recorded yet.
                  </td>
                </tr>
              ) : (
                history.map((cycle, idx) => (
                  <tr key={cycle.cycle_id || idx} className="hover:bg-base-50 transition-colors">
                    <td className="font-mono text-xs">{idx}</td>
                    <td className="font-mono text-xs flex items-center gap-1">
                      <GitCommit size={12} className="opacity-50" />
                      {cycle.strategy_version || 'N/A'}
                    </td>
                    <td>{(cycle.accuracy_before * 100).toFixed(1)}%</td>
                    <td>{(cycle.accuracy_after * 100).toFixed(1)}%</td>
                    <td className={`font-bold ${cycle.accuracy_after > cycle.accuracy_before ? 'text-success' : 'text-error'}`}>
                      {cycle.accuracy_after > cycle.accuracy_before ? '+' : ''}
                      {((cycle.accuracy_after - cycle.accuracy_before) * 100).toFixed(1)}%
                    </td>
                    <td>
                      <div className={`badge badge-sm gap-1 ${cycle.status === 'ADOPTED' ? 'badge-success text-white' : 'badge-error text-white'}`}>
                        {cycle.status === 'ADOPTED' ? <CheckCircle size={10} /> : <XCircle size={10} />}
                        {cycle.status || 'UNKNOWN'}
                      </div>
                    </td>
                    <td className="text-right space-x-1">
                      <button
                        className="btn btn-xs btn-ghost gap-1"
                        onClick={() => viewDetails(cycle)}
                        title="View Details"
                      >
                        <Eye size={12} /> Details
                      </button>
                      {cycle.status === 'ADOPTED' && (
                        <button
                          className="btn btn-xs btn-warning btn-outline gap-1"
                          onClick={() => rollback(cycle.strategy_version)}
                          title="Rollback"
                        >
                          <RotateCcw size={12} /> Rollback
                        </button>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Strategy Diff Viewer (expandable) */}
        {/* <StrategyDiffViewer /> */}
      </div>
    </div>
  );
};

const StrategyDiffViewer = ({ oldCode, newCode }) => {
  // Placeholder for strategy diff viewer
  // Use react-diff-viewer or similar for side-by-side code changes
  return (
    <div className="mt-6">
      <h3 className="text-lg font-semibold mb-2">Strategy Changes</h3>
      <p>Diff viewer for code changes will be implemented here.</p>
      {/* TODO: Integrate react-diff-viewer */}
    </div>
  );
};

export default ImprovementTracker;
import React, { useState, useEffect } from 'react';
import axios from 'axios';
import { useAppStore } from '../store/appStore';
import { Sliders, Save, RefreshCw } from 'lucide-react';

const ModelWeightsPanel = () => {
  const [weights, setWeights] = useState({});
  const [editing, setEditing] = useState({});
  const [loading, setLoading] = useState(false);
  const updateMetrics = useAppStore((state) => state.updateMetrics);

  useEffect(() => {
    const fetchWeights = async () => {
      try {
        const { data } = await axios.get('/api/model-weights');
        setWeights(data || {});
        setEditing(data || {});
      } catch (err) {
        console.warn('Failed to load model weights', err);
      }
    };

    fetchWeights();
  }, []);

  const handleSave = async () => {
    setLoading(true);
    try {
      const { data } = await axios.put('/api/model-weights', editing);
      setWeights(data);
      setEditing(data);
      // Refresh metrics
      const { data: metrics } = await axios.get('/api/metrics');
      updateMetrics(metrics);
    } catch (err) {
      console.error('Failed to save model weights', err);
    } finally {
      setLoading(false);
    }
  };

  const handleReset = () => {
    setEditing(weights);
  };

  return (
    <div className="card bg-base-100 shadow-xl border border-base-200 h-full">
      <div className="card-body p-6">
        <div className="flex items-center gap-3 mb-4">
          <div className="p-3 bg-secondary/10 rounded-full text-secondary">
            <Sliders size={24} />
          </div>
          <div>
            <h3 className="card-title text-xl font-bold">Model Weights</h3>
            <p className="text-xs text-base-content/60">Adjust ensemble parameters</p>
          </div>
        </div>

        <div className="space-y-4 max-h-[300px] overflow-y-auto pr-2 custom-scrollbar">
          {Object.keys(weights).length === 0 ? (
            <div className="text-center py-8 text-base-content/40">
              No model weights available.
            </div>
          ) : (
            Object.keys(weights).map((model) => (
              <div key={model} className="form-control">
                <label className="label py-1">
                  <span className="label-text font-medium text-xs truncate w-2/3" title={model}>{model}</span>
                  <span className="label-text-alt font-mono">{editing[model]?.toFixed(2)}</span>
                </label>
                <input 
                  type="range" 
                  min="0" 
                  max="1" 
                  step="0.05" 
                  value={editing[model] || 0} 
                  className="range range-xs range-primary" 
                  onChange={(e) => setEditing({ ...editing, [model]: parseFloat(e.target.value) || 0 })}
                />
              </div>
            ))
          )}
        </div>

        <div className="card-actions justify-end mt-4 pt-4 border-t border-base-200">
          <button 
            className="btn btn-sm btn-ghost gap-2" 
            onClick={handleReset}
            disabled={loading || JSON.stringify(weights) === JSON.stringify(editing)}
          >
            <RefreshCw size={14} /> Reset
          </button>
          <button 
            className={`btn btn-sm btn-primary gap-2 ${loading ? 'loading' : ''}`} 
            onClick={handleSave}
            disabled={loading || JSON.stringify(weights) === JSON.stringify(editing)}
          >
            {!loading && <Save size={14} />}
            Save Changes
          </button>
        </div>
      </div>
    </div>
  );
};

export default ModelWeightsPanel;

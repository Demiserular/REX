import React, { useState } from 'react';
import axios from 'axios';
import { useAppStore } from '../store/appStore';
import { useWebSocket } from '../hooks/useWebSocket';
import { Play, Zap, Settings, Key, MessageSquare, Cpu, DollarSign, Clock, AlertCircle } from 'lucide-react';

const defaultModels = 'google/gemini-2.0-flash';

const QueryRunner = () => {
  const setQueryTree = useAppStore((state) => state.setQueryTree);
  const updateMetrics = useAppStore((state) => state.updateMetrics);
  const setLatestTrace = useAppStore((state) => state.setLatestTrace);
  const { events } = useWebSocket();

  const [queryText, setQueryText] = useState('Solve the latest ARC puzzle.');
  const [modelsInput, setModelsInput] = useState(defaultModels);
  const [geminiKey, setGeminiKey] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [resultSummary, setResultSummary] = useState(null);
  const [jobId, setJobId] = useState(null);
  const [jobStatus, setJobStatus] = useState(null);
  const [showSettings, setShowSettings] = useState(false);

  const runQuery = async () => {
    const trimmedQuery = queryText.trim();
    if (!trimmedQuery) {
      setError('Enter a query before running.');
      return;
    }

    const models = modelsInput
      .split(',')
      .map((m) => m.trim())
      .filter(Boolean);

    try {
      setLoading(true);
      setError('');

      const headers = {};
      if (geminiKey) headers['X-Gemini-Key'] = geminiKey;
      const response = await axios.post('/api/run', {
        query: trimmedQuery,
        models,
        metadata: { source: 'frontend-demo' }
      }, { headers });

      const { trace, confidence, answer } = response.data;
      setQueryTree(buildQueryTree(trace, confidence));
      setLatestTrace(trace);
      setResultSummary({
        answer,
        confidence,
        uncertainty: response.data.uncertainty,
        latency: response.data.total_latency_ms,
        cost: response.data.total_cost_usd,
        queryId: response.data.query_id,
        models: response.data.models_used
      });

      await refreshMetrics(updateMetrics);
    } catch (err) {
      console.error('Failed to run query', err);
      setError(err?.response?.data?.detail || 'Failed to execute query. Check backend logs.');
    } finally {
      setLoading(false);
    }
  };

  const getModels = () => modelsInput.split(',').map(m => m.trim()).filter(Boolean);

  const runQueryAsync = async () => {
      setLoading(true);
      setError('');
      try {
        const models = getModels();
        const headers = {};
        if (geminiKey) headers['X-Gemini-Key'] = geminiKey;
        const { data } = await axios.post('/api/run-async', {
          query: queryText,
          models: models,
          metadata: { source: 'frontend-demo' }
        }, { headers });
        if (data.job_id) {
          setJobId(data.job_id);
          setJobStatus('queued');
          // Poll job status until finished
          let status = 'queued';
          let jobResult = null;
          while (status && status !== 'finished' && status !== 'failed') {
            // eslint-disable-next-line no-await-in-loop
            const { data: statusObj } = await axios.get(`/api/job/${data.job_id}`);
            status = statusObj.status;
            setJobStatus(status);
            if (status === 'finished') {
              jobResult = statusObj.result;
              break;
            }
            // wait a short time before polling
            // eslint-disable-next-line no-await-in-loop
            await new Promise((r) => setTimeout(r, 1500));
          }

          if (jobResult) {
              const trace = jobResult.trace;
              setQueryTree(buildQueryTree(trace, jobResult.synthesis.confidence));
              setLatestTrace(trace);
              setResultSummary({
                answer: jobResult.synthesis.answer,
                confidence: jobResult.synthesis.confidence,
                uncertainty: jobResult.synthesis.uncertainty_score,
                latency: jobResult.synthesis.latency_ms || 0,
                cost: jobResult.synthesis.cost_usd || 0,
                queryId: jobResult.synthesis.query_id,
                models: models
              });
              await refreshMetrics(updateMetrics);
            }
        } else if (data.result) {
          const trace = data.result.trace;
          setQueryTree(buildQueryTree(trace, data.result.synthesis.confidence));
        }
      } catch (err) {
        console.error('Failed to enqueue async run', err);
        setError(err?.response?.data?.detail || 'Async run failed');
      } finally {
        setLoading(false);
      }
    };

    // Listen for job_completed events via websocket and update UI when job completes
    React.useEffect(() => {
      if (!events || events.length === 0) return;
      const lastEvent = events[events.length - 1];
      if (lastEvent.type === 'job_completed' || lastEvent.type === 'query_completed' || lastEvent.type === 'job_event') {
        const payload = lastEvent.data || lastEvent;
        const result = payload.get ? payload.get('result') : payload.result || payload;
        try {
          const trace = result.trace;
          const synth = result.synthesis;
          if (trace) {
            setQueryTree(buildQueryTree(trace, synth.confidence));
            setLatestTrace(trace);
              setResultSummary({
              answer: synth.answer,
              confidence: synth.confidence,
              uncertainty: synth.uncertainty_score,
              latency: synth.latency_ms || 0,
              cost: synth.cost_usd || 0,
              queryId: synth.query_id,
                models: getModels()
            });
              // update job id/status if present
              if (payload.job_id) {
                setJobId(payload.job_id);
                setJobStatus('finished');
              }
          }
        } catch (e) {
          // ignore malformed events
        }
      }
    }, [events]);

  return (
    <div className="card bg-base-100 shadow-xl border border-base-200">
      <div className="card-body p-6 space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="p-2 bg-primary/10 rounded-lg text-primary">
              <Play size={20} />
            </div>
            <h2 className="card-title text-lg">Run Query</h2>
          </div>
          <button 
            className={`btn btn-ghost btn-sm btn-square ${showSettings ? 'bg-base-200' : ''}`}
            onClick={() => setShowSettings(!showSettings)}
            title="Toggle Settings"
          >
            <Settings size={18} />
          </button>
        </div>

        <div className="form-control w-full">
          <label className="label">
            <span className="label-text font-medium flex items-center gap-2">
              <MessageSquare size={16} /> Query
            </span>
          </label>
          <textarea
            className="textarea textarea-bordered h-24 focus:textarea-primary transition-all"
            value={queryText}
            onChange={(event) => setQueryText(event.target.value)}
            placeholder="Describe what you want the orchestrator to solve..."
          />
        </div>

        {showSettings && (
          <div className="bg-base-200/50 p-4 rounded-lg space-y-3 animate-in fade-in slide-in-from-top-2">
            <div className="form-control w-full">
              <label className="label">
                <span className="label-text text-xs font-medium flex items-center gap-2">
                  <Cpu size={14} /> Models (comma separated)
                </span>
              </label>
              <input
                type="text"
                className="input input-sm input-bordered"
                value={modelsInput}
                onChange={(event) => setModelsInput(event.target.value)}
                placeholder={defaultModels}
              />
            </div>

            <div className="form-control w-full">
              <label className="label">
                <span className="label-text text-xs font-medium flex items-center gap-2">
                  <Key size={14} /> Gemini API Key (optional)
                </span>
              </label>
              <input
                type="password"
                className="input input-sm input-bordered"
                value={geminiKey}
                onChange={(event) => setGeminiKey(event.target.value)}
                placeholder="AIza..."
              />
            </div>
          </div>
        )}

        {error && (
          <div className="alert alert-error text-sm py-2 rounded-lg flex items-center gap-2">
            <AlertCircle size={18} />
            <span>{error}</span>
          </div>
        )}

        <div className="flex flex-wrap gap-3 pt-2">
          <button
            className={`btn btn-primary flex-1 gap-2 shadow-lg shadow-primary/20 hover:shadow-primary/40 transition-all ${loading ? 'loading' : ''}`}
            onClick={runQuery}
            disabled={loading}
          >
            {!loading && <Play size={18} />}
            {loading ? 'Running...' : 'Run Query'}
          </button>

          <button
            className={`btn btn-outline btn-accent flex-1 gap-2 ${loading ? 'loading' : ''}`}
            onClick={runQueryAsync}
            disabled={loading}
          >
            {!loading && <Zap size={18} />}
            {loading ? 'Queuing...' : 'Run Async'}
          </button>
        </div>

        {jobId && (
          <div className="alert alert-info text-sm py-2">
            <span>Job ID: {jobId} — Status: {jobStatus || 'queued'}</span>
          </div>
        )}

        {resultSummary && (
          <ResultSummary summary={resultSummary} />
        )}
      </div>
    </div>
  );
};

const ResultSummary = ({ summary }) => (
  <div className="bg-base-200/50 p-4 rounded-lg border border-base-200 mt-4 animate-in fade-in zoom-in-95">
    <div className="flex items-center justify-between mb-3">
      <h3 className="font-bold text-sm uppercase tracking-wider text-base-content/70">Latest Run Result</h3>
      <span className="text-xs font-mono bg-base-300 px-2 py-1 rounded text-base-content/60">{summary.queryId}</span>
    </div>
    
    <div className="bg-base-100 p-3 rounded border border-base-200 mb-4 shadow-sm">
      <p className="text-sm leading-relaxed">{summary.answer}</p>
    </div>

    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
      <div className="bg-base-100 p-2 rounded border border-base-200">
        <div className="text-base-content/50 mb-1">Confidence</div>
        <div className="font-bold text-success">{(summary.confidence * 100).toFixed(1)}%</div>
      </div>
      <div className="bg-base-100 p-2 rounded border border-base-200">
        <div className="text-base-content/50 mb-1">Uncertainty</div>
        <div className="font-bold text-warning">{(summary.uncertainty * 100).toFixed(1)}%</div>
      </div>
      <div className="bg-base-100 p-2 rounded border border-base-200">
        <div className="text-base-content/50 mb-1 flex items-center gap-1"><Clock size={10}/> Latency</div>
        <div className="font-bold">{summary.latency.toFixed(1)} ms</div>
      </div>
      <div className="bg-base-100 p-2 rounded border border-base-200">
        <div className="text-base-content/50 mb-1 flex items-center gap-1"><DollarSign size={10}/> Cost</div>
        <div className="font-bold">${summary.cost.toFixed(4)}</div>
      </div>
    </div>
    
    <div className="mt-3 text-xs text-base-content/50 flex items-center gap-2">
      <Cpu size={12} />
      <span>Models: {summary.models.join(', ')}</span>
    </div>
  </div>
);

const refreshMetrics = async (updateMetrics) => {
  try {
    const { data } = await axios.get('/api/metrics');
    updateMetrics(data);
  } catch (err) {
    console.warn('Unable to refresh metrics', err);
  }
};

const buildQueryTree = (trace, synthesisConfidence) => {
  if (!trace) return [];

  const nodes = [];

  nodes.push({
    id: trace.query.id,
    type: 'root',
    text: trace.query.text,
    confidence: synthesisConfidence,
    status: 'completed',
    parent_id: null,
    model: 'orchestrator',
    relevance_weight: 1
  });

  trace.sub_queries.forEach((subQuery, idx) => {
    nodes.push({
      id: subQuery.id,
      type: 'subquery',
      text: subQuery.text,
      confidence: 0.7,
      status: 'completed',
      parent_id: trace.query.id,
      model: subQuery.category,
      relevance_weight: 1 - idx * 0.1
    });
  });

  trace.responses.forEach((response, idx) => {
    nodes.push({
      id: `${response.model_name}-${idx}-${response.query_id}`,
      type: 'response',
      text: response.response_text,
      confidence: response.confidence_score,
      status: 'completed',
      parent_id: response.query_id,
      model: response.model_name,
      relevance_weight: 0.5
    });
  });

  return nodes;
};

export default QueryRunner;

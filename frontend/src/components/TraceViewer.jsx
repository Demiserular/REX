import React, { useState } from 'react';
import { Search, ChevronDown, ChevronRight, Clock, DollarSign, Zap, MessageSquare, Layers } from 'lucide-react';

const TraceViewer = ({ trace }) => {
  if (!trace) return null;

  const { query, sub_queries, responses, synthesis } = trace;

  // Group responses by sub-query id
  const responsesBySub = {};
  (responses || []).forEach((r) => {
    const key = r.query_id;
    if (!responsesBySub[key]) responsesBySub[key] = [];
    responsesBySub[key].push(r);
  });

  const [collapsed, setCollapsed] = useState({});

  const toggle = (id) => setCollapsed(prev => ({ ...prev, [id]: !prev[id] }));

  return (
    <div className="card bg-base-100 shadow-xl border border-base-200 h-full">
      <div className="card-body p-6">
        <div className="flex items-center gap-3 mb-4">
          <div className="p-3 bg-accent/10 rounded-full text-accent">
            <Search size={24} />
          </div>
          <div>
            <h3 className="card-title text-xl font-bold">Trace Viewer</h3>
            <p className="text-xs text-base-content/60">Execution trace analysis</p>
          </div>
        </div>

        <div className="space-y-4">
          <div className="p-4 bg-base-200/50 rounded-lg border border-base-200">
            <div className="flex items-center gap-2 mb-2 text-sm font-semibold text-base-content/70">
              <MessageSquare size={16} />
              <span>Original Query</span>
            </div>
            <p className="text-base-content font-medium">{query?.text || query}</p>
          </div>

          <div className="p-4 bg-primary/5 rounded-lg border border-primary/10">
            <div className="flex items-center gap-2 mb-2 text-sm font-semibold text-primary">
              <Layers size={16} />
              <span>Synthesis</span>
            </div>
            <p className="text-base-content">{synthesis?.answer || synthesis}</p>
          </div>

          <div>
            <h4 className="font-bold text-sm uppercase tracking-wider text-base-content/50 mb-3">Sub-queries</h4>
            <div className="space-y-2">
              {sub_queries && sub_queries.map((sq, i) => (
                <div key={sq.id} className="collapse collapse-arrow border border-base-200 bg-base-100 rounded-box">
                  <input type="checkbox" checked={!collapsed[sq.id]} onChange={() => toggle(sq.id)} /> 
                  <div className="collapse-title flex items-center gap-3 pr-4 py-3 min-h-0">
                    <div className="badge badge-outline badge-sm">{sq.category}</div>
                    <span className="font-medium text-sm truncate flex-1">{sq.text}</span>
                    <div className="badge badge-ghost badge-sm">P{sq.priority}</div>
                  </div>
                  
                  <div className="collapse-content">
                    {/* Timeline bar with average latency */}
                    {(responsesBySub[sq.id] || []).length > 0 && (
                      <div className="mb-4 mt-2">
                        {(() => {
                          const avgLatency = (responsesBySub[sq.id].reduce((acc, r) => acc + (r.latency_ms || 0), 0) / responsesBySub[sq.id].length) || 0;
                          const pct = Math.min(100, Math.max(1, Math.round((avgLatency / (trace.total_latency_ms || 1)) * 100)));
                          return (
                            <div className="flex items-center gap-2 text-xs text-base-content/60">
                              <Clock size={12} />
                              <span>Avg Latency: {avgLatency.toFixed(0)}ms</span>
                              <div className="flex-1 h-1.5 bg-base-200 rounded-full overflow-hidden">
                                <div className="bg-secondary h-full rounded-full" style={{ width: `${pct}%` }} />
                              </div>
                            </div>
                          );
                        })()}
                      </div>
                    )}

                    {responsesBySub[sq.id] && (
                      <div className="space-y-2">
                        {responsesBySub[sq.id].map((r, idx) => (
                          <div key={`${r.model_name}-${r.query_id}-${idx}`} className="p-3 bg-base-200/30 rounded-lg text-sm">
                            <div className="flex items-center justify-between mb-2">
                              <div className="badge badge-primary badge-sm">{r.model_name}</div>
                              <div className="flex gap-3 text-xs text-base-content/60">
                                <span className="flex items-center gap-1"><Zap size={10} /> {r.confidence_score}</span>
                                <span className="flex items-center gap-1"><Clock size={10} /> {r.latency_ms}ms</span>
                                <span className="flex items-center gap-1"><DollarSign size={10} /> ${r.cost_usd}</span>
                              </div>
                            </div>
                            <p className="text-base-content/80 leading-relaxed">{r.response_text}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default TraceViewer;

import React from 'react';
import { useWebSocket } from '../hooks/useWebSocket';
import { Activity, Zap, Server, Clock } from 'lucide-react';

const EventPanel = () => {
  const { isConnected, events } = useWebSocket('ws://localhost:8000/ws');

  return (
    <div className="card bg-base-100 shadow-xl border border-base-200 h-full">
      <div className="card-body p-4">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Activity className="text-primary" size={20} />
            <h3 className="card-title text-lg">Live Events</h3>
          </div>
          <div className={`badge ${isConnected ? 'badge-success' : 'badge-error'} gap-2`}>
            <div className={`w-2 h-2 rounded-full ${isConnected ? 'bg-white animate-pulse' : 'bg-white/50'}`}></div>
            {isConnected ? 'Connected' : 'Disconnected'}
          </div>
        </div>

        <div className="overflow-y-auto max-h-[300px] space-y-2 pr-2 custom-scrollbar">
          {events.length === 0 ? (
            <div className="text-center py-8 text-base-content/40 flex flex-col items-center gap-2">
              <Server size={32} className="opacity-20" />
              <p className="text-sm">Waiting for events...</p>
            </div>
          ) : (
            events.slice().reverse().map((evt, idx) => (
              <div key={idx} className="alert alert-ghost bg-base-200/50 py-2 px-3 rounded-lg flex flex-col items-start gap-1 border border-base-200">
                <div className="flex items-center justify-between w-full">
                  <span className="font-semibold text-xs uppercase tracking-wider text-primary flex items-center gap-1">
                    <Zap size={12} /> {evt.type}
                  </span>
                  <span className="text-[10px] text-base-content/40 flex items-center gap-1">
                    <Clock size={10} /> {new Date().toLocaleTimeString()}
                  </span>
                </div>
                <div className="text-xs font-mono break-all opacity-80">
                  {JSON.stringify(evt.data || evt).substring(0, 100)}
                  {JSON.stringify(evt.data || evt).length > 100 && '...'}
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};

export default EventPanel;

import React from 'react';
import QueryTree from './components/QueryTree';
import MetricsPanel from './components/MetricsPanel';
import ImprovementTracker from './components/ImprovementTracker';
import ARCTaskViewer from './components/ARCTaskViewer';
import { useAppStore } from './store/appStore';
import QueryRunner from './components/QueryRunner';
import EventPanel from './components/EventPanel';
import ModelWeightsPanel from './components/ModelWeightsPanel';
import { Cpu, Layers } from 'lucide-react';

function App() {
  const latestTrace = useAppStore(state => state.latestTrace);
  return (
    <div className="min-h-screen bg-base-200/40 pb-12">
      <header className="sticky top-0 z-50 bg-base-100/80 backdrop-blur-md border-b border-base-200 mb-8">
        <div className="container mx-auto max-w-7xl px-4 py-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="p-2 bg-primary/10 rounded-lg text-primary">
              <Cpu size={28} />
            </div>
            <div>
              <h1 className="text-2xl font-bold bg-clip-text text-transparent bg-gradient-to-r from-primary to-secondary">REX</h1>
              <p className="text-xs font-medium text-base-content/60 flex items-center gap-1">
                <Layers size={12} /> Recursive AI Orchestration
              </p>
            </div>
          </div>
          <div className="badge badge-ghost gap-2">
            <div className="w-2 h-2 rounded-full bg-emerald-500"></div>
            <span className="text-xs font-medium">Online</span>
          </div>
        </div>
      </header>

      <div className="container mx-auto max-w-7xl px-4 grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="space-y-6">
          <QueryRunner />
          <MetricsPanel />
          <ModelWeightsPanel />
        </div>

        <div className="space-y-6">
          <EventPanel />
          <QueryTree />
          <ImprovementTracker />
          <ARCTaskViewer trace={latestTrace} />
        </div>
      </div>
    </div>
  );
}

export default App;
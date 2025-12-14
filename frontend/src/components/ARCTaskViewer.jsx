import React from 'react';
import TraceViewer from './TraceViewer';
import { Grid, Check, AlertTriangle, Brain } from 'lucide-react';

const ARCTaskViewer = ({ task, solution, trace }) => {
  const renderGrid = (grid, label) => {
    if (!grid || !grid.length) return null;

    return (
      <div className="mb-4">
        <h4 className="text-xs font-bold uppercase tracking-wider text-base-content/60 mb-2 flex items-center gap-1">
          <Grid size={12} /> {label}
        </h4>
        <div
          className="inline-grid gap-0.5 bg-base-300 p-1 rounded border border-base-300 shadow-sm"
          style={{
            gridTemplateColumns: `repeat(${grid[0].length}, 1fr)`
          }}
        >
          {grid.flat().map((cell, idx) => (
            <div
              key={idx}
              className="w-6 h-6 sm:w-8 sm:h-8 transition-all hover:opacity-80"
              style={{ backgroundColor: getColorForCell(cell) }}
              title={`Value: ${cell}`}
            />
          ))}
        </div>
      </div>
    );
  };

  const getColorForCell = (value) => {
    // ARC color palette (0-9)
    const colors = [
      '#000000', '#0074D9', '#FF4136', '#2ECC40',
      '#FFDC00', '#AAAAAA', '#F012BE', '#FF851B',
      '#7FDBFF', '#870C25'
    ];
    return colors[value] || '#FFFFFF';
  };

  if (!task && !trace) {
    return (
      <div className="card bg-base-100 shadow-xl border border-base-200 h-full">
        <div className="card-body items-center justify-center text-center p-8 text-base-content/40">
          <Brain size={48} className="mb-4 opacity-20" />
          <h3 className="text-lg font-bold">ARC Task Viewer</h3>
          <p className="text-sm">Select a task or run a query to view details.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="card bg-base-100 shadow-xl border border-base-200">
      <div className="card-body p-6">
        <div className="flex items-center gap-3 mb-6">
          <div className="p-3 bg-info/10 rounded-full text-info">
            <Brain size={24} />
          </div>
          <div>
            <h3 className="card-title text-xl font-bold">
              {task ? `Task: ${task.id}` : 'Trace Details'}
            </h3>
            <p className="text-xs text-base-content/60">Visual reasoning task</p>
          </div>
        </div>

        {/* Training Examples */}
        {task && task.train_examples && (
          <div className="mb-8">
            <h3 className="text-sm font-bold uppercase tracking-wider text-base-content/40 mb-4 border-b border-base-200 pb-2">
              Training Examples
            </h3>
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
              {task.train_examples.map((example, idx) => (
                <div key={idx} className="flex gap-4 p-4 bg-base-50 rounded-xl border border-base-100">
                  {renderGrid(example.input, `Input ${idx + 1}`)}
                  <div className="divider divider-horizontal mx-0">→</div>
                  {renderGrid(example.output, `Output ${idx + 1}`)}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Test Input & Prediction */}
        {task && (
          <div className="mb-6">
            <h3 className="text-sm font-bold uppercase tracking-wider text-base-content/40 mb-4 border-b border-base-200 pb-2">
              Test Case
            </h3>
            <div className="flex flex-wrap gap-8 p-4 bg-base-50 rounded-xl border border-base-100">
              {renderGrid(task.test_input, "Test Input")}
              {solution && (
                <>
                  <div className="divider divider-horizontal mx-0">→</div>
                  {renderGrid(solution.predicted_output, "Predicted Output")}
                </>
              )}
              {task.expected_output && (
                <>
                  <div className="divider divider-horizontal mx-0">Expected</div>
                  {renderGrid(task.expected_output, "Expected Output")}
                </>
              )}
            </div>
          </div>
        )}

        {/* Hypothesis Overlay */}
        {solution && (
          <div className="alert bg-base-200/50 border border-base-300 mb-6">
            <div className="flex-1">
              <h4 className="font-bold text-sm mb-1 flex items-center gap-2">
                <Brain size={16} /> Hypothesis
              </h4>
              <p className="text-sm opacity-80">{solution.hypothesis}</p>
            </div>
            <div className={`badge ${solution.confidence > 0.8 ? 'badge-success' : 'badge-warning'} gap-1`}>
              {solution.confidence > 0.8 ? <Check size={12} /> : <AlertTriangle size={12} />}
              {(solution.confidence * 100).toFixed(0)}% Conf
            </div>
          </div>
        )}

        {/* Model Predictions Comparison */}
        <ModelPredictionsPanel task={task} />
        {trace && <TraceViewer trace={trace} />}
      </div>
    </div>
  );
};

const ModelPredictionsPanel = ({ task }) => {
  // Placeholder for comparing predictions from different models
  return (
    <div className="collapse collapse-arrow bg-base-50 border border-base-200 rounded-box mt-4">
      <input type="checkbox" /> 
      <div className="collapse-title text-sm font-medium flex items-center gap-2">
        <Grid size={16} /> Model Predictions Comparison
      </div>
      <div className="collapse-content"> 
        <p className="text-sm text-base-content/60">Compare outputs from different models here.</p>
        {/* TODO: Implement model comparison grid */}
      </div>
    </div>
  );
};

export default ARCTaskViewer;
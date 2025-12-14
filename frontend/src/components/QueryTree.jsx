import React from 'react';
import ReactFlow, {
  Background,
  Controls,
  MiniMap
} from 'react-flow-renderer';
import { useAppStore } from '../store/appStore';
import { GitBranch } from 'lucide-react';

// Helper functions defined outside component to avoid hoisting issues
const getColorByConfidence = (confidence) => {
  // Green gradient: high confidence
  // Yellow: medium
  // Red: low
  const hue = (confidence || 0) * 120; // 0 (red) to 120 (green)
  return `hsl(${hue}, 70%, 90%)`;
};

const getStrokeWidthByRelevance = (relevance) => {
  return Math.max(1, (relevance || 0) * 5); // Scale relevance to stroke width
};

const QueryTree = () => {
  const queryTree = useAppStore(state => state.queryTree);

  // Transform query tree to React Flow format
  const nodes = queryTree.map(query => ({
    id: query.id,
    type: query.type, // 'root', 'subquery', 'response'
    data: {
      label: (
        <div className="text-xs">
          <div className="font-bold mb-1 truncate">{query.model}</div>
          <div className="line-clamp-2">{query.text}</div>
          <div className="mt-1 flex justify-between items-center opacity-70">
            <span>{(query.confidence * 100).toFixed(0)}% conf</span>
            <span className="uppercase text-[10px]">{query.status}</span>
          </div>
        </div>
      ),
      confidence: query.confidence,
      model: query.model,
      status: query.status // 'pending', 'completed', 'failed'
    },
    position: calculatePosition(query, queryTree), // Auto-layout
    style: {
      background: getColorByConfidence(query.confidence),
      border: query.status === 'failed' ? '2px solid #f87171' : '1px solid #e2e8f0',
      padding: '8px',
      borderRadius: '8px',
      width: 200,
      fontSize: '12px',
      boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)'
    }
  }));

  const edges = queryTree
    .filter(q => q.parent_id)
    .map(q => ({
      id: `${q.parent_id}-${q.id}`,
      source: q.parent_id,
      target: q.id,
      animated: q.status === 'pending',
      style: {
        strokeWidth: getStrokeWidthByRelevance(q.relevance_weight),
        stroke: '#94a3b8'
      }
    }));

  const onNodeClick = (event, node) => {
    // Show detailed info in sidebar
    useAppStore.setState({ selectedNode: node });
  };

  return (
    <div className="card bg-base-100 shadow-xl border border-base-200">
      <div className="card-body p-0">
        <div className="p-4 border-b border-base-200 flex items-center gap-2">
          <div className="p-2 bg-accent/10 rounded-lg text-accent">
            <GitBranch size={20} />
          </div>
          <h3 className="card-title text-lg">Execution Trace</h3>
        </div>
        <div className="h-[400px] w-full bg-base-50/50">
          <ReactFlow nodes={nodes} edges={edges} onNodeClick={onNodeClick} fitView>
            <Background color="#cbd5e1" gap={16} />
            <Controls className="bg-white shadow-lg border border-base-200 rounded-lg p-1" />
            <MiniMap 
              nodeStrokeColor={(n) => {
                if (n.style?.background) return n.style.background;
                return '#eee';
              }}
              nodeColor={(n) => {
                if (n.style?.background) return n.style.background;
                return '#fff';
              }}
              nodeBorderRadius={2}
              className="bg-white shadow-lg border border-base-200 rounded-lg"
            />
          </ReactFlow>
        </div>
      </div>
    </div>
  );
};

// Auto-layout algorithm (hierarchical tree)
const calculatePosition = (query, queryTree) => {
  // Use depth and sibling index for positioning
  const depth = getDepth(query, queryTree);
  const siblingIndex = getSiblingIndex(query, queryTree);

  return {
    x: siblingIndex * 250,
    y: depth * 150
  };
};

const getDepth = (query, queryTree) => {
  let depth = 0;
  let current = query;
  while (current.parent_id) {
    depth++;
    current = queryTree.find(q => q.id === current.parent_id);
    if (!current) break;
  }
  return depth;
};

const getSiblingIndex = (query, queryTree) => {
  if (!query.parent_id) return 0;
  const siblings = queryTree.filter(q => q.parent_id === query.parent_id);
  return siblings.findIndex(q => q.id === query.id);
};

export default QueryTree;
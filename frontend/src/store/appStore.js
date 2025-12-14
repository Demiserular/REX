import { create } from 'zustand';

export const useAppStore = create((set) => ({
  // Query state
  currentQuery: null,
  queryTree: [],
  selectedNode: null,
  latestTrace: null,

  // Metrics
  metrics: {
    queriesPerSecond: 0,
    p95Latency: 0,
    p50Latency: 0,
    tokensPerMin: 0,
    cumulativeCost: 0
  },

  // Improvement cycles
  improvementHistory: [],

  // Actions
  addQueryNode: (node) => set((state) => ({
    queryTree: [...state.queryTree, node]
  })),

  setQueryTree: (nodes) => set({
    queryTree: nodes
  }),
  setLatestTrace: (trace) => set({ latestTrace: trace }),

  updateMetrics: (newMetrics) => set((state) => ({
    metrics: { ...state.metrics, ...newMetrics }
  })),

  addImprovementCycle: (cycle) => set((state) => ({
    improvementHistory: [...state.improvementHistory, cycle]
  })),

  setSelectedNode: (node) => set({ selectedNode: node })
}));
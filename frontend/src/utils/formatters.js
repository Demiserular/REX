export const formatPercentage = (value) => {
  return `${(value * 100).toFixed(1)}%`;
};

export const formatTime = (seconds) => {
  if (seconds < 1) {
    return `${(seconds * 1000).toFixed(0)}ms`;
  }
  return `${seconds.toFixed(1)}s`;
};

export const formatCurrency = (amount) => {
  return `$${amount.toFixed(4)}`;
};

export const formatAccuracy = (accuracy) => {
  return formatPercentage(accuracy);
};
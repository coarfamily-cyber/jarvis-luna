/**
 * ASI 모드 및 고성능 추론 설정
 */
module.exports = {
  asiModeEnabled: process.env.ASI_MODE_ENABLED === 'true' || true,
  maxParallelWorkers: parseInt(process.env.MAX_PARALLEL_WORKERS, 10) || 8,
  defaultTemperature: parseFloat(process.env.DEFAULT_TEMPERATURE) || 0.2,
  modelTier: process.env.MODEL_TIER || 'ada-high-performance',
};

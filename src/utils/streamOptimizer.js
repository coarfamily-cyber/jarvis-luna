/**
 * 고성능 스트리밍 및 비동기 처리 최적화 유틸리티
 */
async function optimizeStreamResponse(stream, onChunk) {
  if (!stream) {
    throw new Error('스트림 객체가 유효하지 않습니다.');
  }
  
  for await (const chunk of stream) {
    if (onChunk && typeof onChunk === 'function') {
      onChunk(chunk);
    }
  }
}

module.exports = {
  optimizeStreamResponse,
};

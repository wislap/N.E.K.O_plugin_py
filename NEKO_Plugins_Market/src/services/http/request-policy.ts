export function canRetryRequest(signal?: AbortSignal | null) {
  return !signal?.aborted;
}

export function throwIfAborted(signal?: AbortSignal | null) {
  if (!canRetryRequest(signal)) {
    throw signal?.reason ?? new DOMException('The operation was aborted', 'AbortError');
  }
}

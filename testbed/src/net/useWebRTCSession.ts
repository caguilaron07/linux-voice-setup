export interface IceCandidateEvent {
  readonly candidate: string | null;
  readonly sdpMid: string | null;
}

/** Collects ICE candidates and flushes them once the remote description is set. */
export function createCandidateQueue() {
  const pending: string[] = [];
  let remoteReady = false;

  /** Queues a candidate until the remote side is ready, then sends it immediately. */
  function onIceCandidate(event: IceCandidateEvent, send: (c: string) => void): void {
    if (event.candidate === null) return; // end-of-candidates marker
    if (remoteReady) send(event.candidate);
    else pending.push(event.candidate);
  }

  /** Marks the remote description as applied and drains queued candidates. */
  function markRemoteReady(send: (c: string) => void): void {
    remoteReady = true;
    while (pending.length > 0) send(pending.shift() as string);
  }

  return { onIceCandidate, markRemoteReady } as const;
}

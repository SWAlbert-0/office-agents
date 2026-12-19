// Each document keeps its original session binding. The cookie may change in another tab.
export let session;
let channel,
  leaving = false;
export const headers = () => (session?.team ? { 'X-Office-Session': session.csrf || 'start' } : {});
export function leaveSession(notify = true) {
  if (leaving) return;
  leaving = true;
  if (notify) channel?.postMessage('changed');
  document.body.replaceChildren();
  history.replaceState(null, '', './');
  location.reload();
}
export function leavingSession() {
  return leaving;
}
export async function localFetch(path, init = {}) {
  const res = await fetch(path, {
    ...init,
    headers: { ...init.headers, ...headers() },
    cache: 'no-store',
  });
  if (session?.user && res.status === 401) leaveSession(false);
  return res;
}
export async function connect() {
  const res = await fetch('/api/session', { cache: 'no-store' });
  if (!res.ok) throw Error('无法读取工作空间。');
  session = await res.json();
  if (!session.team) return;
  if ('BroadcastChannel' in window) {
    channel = new BroadcastChannel('office-account');
    channel.onmessage = () => leaveSession(false);
  }
  if (!session.user) return;
  const check = async () => {
    if (leaving || document.hidden) return;
    try {
      const response = await fetch('/api/session', { cache: 'no-store' });
      if (response.ok && (await response.json()).csrf !== session.csrf) leaveSession(false);
    } catch {
      /* A temporary connection error must not discard a draft. */
    }
  };
  window.addEventListener('pageshow', (e) => {
    if (e.persisted) check();
  });
  document.addEventListener('visibilitychange', check);
  setInterval(check, 30000);
}
export function signedIn() {
  channel?.postMessage('changed');
  location.reload();
}

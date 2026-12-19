import { connect, localFetch, session } from './session.js';

// Both entry pages use the same server configuration. A missing response cannot identify a provider.
export async function readInference() {
  let info;
  try {
    const response = await localFetch('/api/inference', { signal: AbortSignal.timeout(5000) });
    if (response.ok) info = await response.json();
  } catch {
    // A failed check must leave local writing and task history accessible.
  }
  const known = ['ollama', 'online'].includes(info?.provider);
  const model = typeof info?.model === 'string' ? info.model.trim() : '';
  const ready = known && info.available === true;
  const provider = !known ? '模型来源未确认' : info.provider === 'ollama' ? '本机 Ollama' : '在线模型';
  const label = ready && typeof info.label === 'string' && info.label ? info.label : provider;
  const name = model && !label.includes(model) ? `${label} · ${model}` : label;
  const tip = ready
    ? ''
    : info?.available === true
      ? '请核对 OpenClaw 网关的模型配置。'
      : '未检测到可用网关。请启动本机 OpenClaw 网关并核对配置。';
  const fee = !known
    ? '提交前请核实数据去向和费用。'
    : info.provider === 'ollama'
      ? '本机推理，无调用费。'
      : '数据将发送给模型服务商，可能收费。';
  return { name, ready, tip, fee };
}

async function start() {
  await connect();
  const quick = location.pathname.endsWith('/quick.html');
  const params = new URLSearchParams(location.search);
  const target = new URLSearchParams();
  if (params.get('task')) target.set('task', params.get('task'));
  else if (['tech', 'admin'].includes(params.get('scene'))) target.set('scene', params.get('scene'));
  if (session.team && !session.user) {
    if (quick) {
      target.set('quick', '1');
      location.replace('./?' + target);
    } else (await import('./team.js')).signIn();
  } else if (quick) await import('./app.js');
  else if (params.has('quick') || target.has('scene'))
    location.replace('./quick.html' + (target.size ? '?' + target : ''));
  else await import('./workspace.js');
}

start().catch((error) => {
  document.body.textContent = '工作空间暂时无法加载，请检查本机服务后刷新页面。';
  console.error(error);
});

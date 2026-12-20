import { $, h, action, title, btn, api, toast, problem, icon, page } from './ui.js';
import { session } from './session.js';

let current;
let active;
let ollamaChecked = false;

const profile = (id) => ({ ...(current?.providers?.[id] || {}), id, label: current?.providers?.[id]?.label || id });
const sourceLabel = () => current?.source === 'saved' ? '本机目录' : current?.source === 'environment' ? '进程环境变量' : '默认目录';
const statusFor = (id) => profile(id).auth?.configured ? profile(id).auth.source || '已配置' : '未配置';
const gatewayState = () => {
  const gateway = current?.gateway || {};
  return gateway.checking ? h`<span class="provider-dot"></span>正在检测网关…` : gateway.available ? h`<span class="provider-dot live"></span>网关运行中 · ${gateway.model || '模型已配置'}` : h`<span class="provider-dot"></span>网关未运行`;
};
const groups = () => {
  const items = Object.values(current?.providers || {}).filter((item) => item.id !== 'custom' || item.auth?.configured || item.base_url || item.model);
  return [
    { title: '本地引擎', items: ['local', 'ollama'].map((id) => items.find((item) => item.id === id)).filter(Boolean) },
    { title: '云端服务商', items: items.filter((item) => item.kind === 'online') },
  ].filter((group) => group.items.length);
};
const adminWritable = () => !session?.team || session.user?.admin;
const newConnectionId = () => `custom-${crypto.randomUUID().replaceAll('-', '').slice(0, 10)}`;

function gatewayMismatch() {
  return current?.gateway?.available && current.providers?.[active]?.model && current.gateway.model !== current.providers[active].model;
}

function syncModelsChrome() {
  const summary = $('.models-summary');
  const item = profile(active);
  if (summary) {
    summary.querySelector('strong').textContent = `${item.label} · ${item.model || '无需模型'}`;
    summary.querySelector('span').textContent = `配置来源 · ${sourceLabel()}`;
    $('.models-gateway', summary).innerHTML = gatewayState();
  }
  page.querySelectorAll('[data-model-provider]').forEach((button) => {
    const value = profile(button.dataset.modelProvider);
    const selected = button.dataset.modelProvider === active;
    button.classList.toggle('selected', selected);
    button.querySelector('.provider-state')?.classList.toggle('active', selected);
    button.querySelector('.provider-state')?.classList.toggle('ready', Boolean(value.auth?.configured));
    button.querySelector('small').textContent = value.source === 'user' ? '自定义连接' : value.kind === 'local' ? '零模型运行' : value.kind === 'ollama' ? 'Ollama 模型目录' : statusFor(value.id);
  });
}

function envInfo(item) {
  return h`<div class="models-env-info" data-env-info ${item.auth_mode === 'env' ? '' : 'hidden'}><strong>进程环境变量</strong><p>读取 <code>OFFICE_API_KEY</code>、<code>OFFICE_BASE_URL</code>、<code>OFFICE_MODEL</code>。当前配置状态：${item.auth?.configured ? '已检测到匹配配置' : '未检测到匹配配置'}。</p></div>`;
}

function modelList(models) {
  return models.length ? h`<div class="models-model-list">${models.map((model) => h`<div class="models-model-row"><span class="model-state ${model.supported ? 'ready' : ''}"></span><strong>${model.name}</strong><span>${model.remote ? '远程标识' : model.supported ? 'completion · 可建报' : '缺少 completion'}</span></div>`)}</div>` : h`<div class="models-empty">${ollamaChecked ? '已检测 · 0 个模型。未检测到本机 Ollama 模型，请确认 Ollama 已启动并安装模型后重试。' : '尚未读取本机模型目录。点击“刷新目录”后显示结果。'}</div>`;
}

function detailMarkup(item) {
  const models = current.ollama_models || [];
  if (item.kind === 'local') return h`<div class="models-detail-head"><div><small>离线工作流</small><h2>本地规则</h2><p>统计、排版、人工审核和导出全部在本机完成。</p></div><span class="provider-chip ready">已就绪</span></div><div class="models-stats"><div><strong>0</strong><span>模型请求</span></div><div><strong>本机</strong><span>数据去向</span></div><div><strong>稳妥起草</strong><span>适合场景</span></div></div><div class="models-info"><strong>当前流程</strong><p>先生成可编辑大纲和统计依据，需要时再切换模型服务。</p></div>`;
  if (item.kind === 'ollama') return h`<div class="models-detail-head"><div><small>本机推理</small><h2>本机模型</h2><p>从本机 Ollama 读取模型，报告资料不会离开当前设备。</p></div><div class="models-actions"><button class="bare compact" data-model-action="ollama-refresh">刷新目录</button><button class="primary compact" data-model-action="test">测试连接</button></div></div><div class="models-fields"><label>Ollama 地址<input name="base_url" value="${item.base_url}" readonly></label><label>用于建报的模型<select name="model">${models.length ? models.map((model) => h`<option value="${model.name}" ${model.name === item.model ? 'selected' : ''} ${model.supported ? '' : 'disabled'}>${model.name}</option>`) : h`<option>${item.model || '尚未选择模型'}</option>`}</select></label></div><div class="models-section-head"><h3>本机模型目录</h3><span>${models.length ? `已发现 ${models.length} 个模型` : ollamaChecked ? '已检测 · 0 个模型' : '等待刷新'}</span></div>${modelList(models)}`;
  return h`<div class="models-detail-head"><div><small>在线连接</small><h2>${item.label}</h2><p>连接目录与认证凭据分离保存。当前状态：${statusFor(item.id)}。</p></div><button class="primary compact" data-model-action="test">测试连接</button></div><div class="models-section-head"><h3>连接设置</h3><span>先测试，再保存</span></div><div class="models-fields"><label>API 协议<select name="api"><option value="openai-completions" ${item.api === 'openai-completions' ? 'selected' : ''}>OpenAI Chat Completions</option><option value="openai-responses" ${item.api === 'openai-responses' ? 'selected' : ''}>OpenAI Responses</option><option value="anthropic-messages" ${item.api === 'anthropic-messages' ? 'selected' : ''}>Anthropic Messages</option></select></label><label>认证方式<select name="auth_mode"><option value="api_key" ${item.auth_mode === 'api_key' ? 'selected' : ''}>API Key</option><option value="env" ${item.auth_mode === 'env' ? 'selected' : ''}>进程环境变量</option></select></label><label>API 地址<input name="base_url" value="${item.base_url || ''}" placeholder="https://api.example.com/v1"></label><label>模型名称<input name="model" value="${item.model || ''}" placeholder="例如 DeepSeek-Flash"></label><label class="models-key" ${item.auth_mode === 'api_key' ? '' : 'hidden'}>API Key<input name="api_key" type="password" placeholder="输入新的 API Key"></label></div>${envInfo(item)}<div class="models-danger">${item.auth?.configured ? btn('clearProviderKey','清除已保存凭据','close','text-danger compact') : ''}${item.source === 'user' ? btn('deleteProvider','删除连接','close','text-danger compact') : ''}</div><div class="models-info"><strong>隔离认证状态</strong><p>${current.openclaw_auth?.available ? '已发现隔离 OpenClaw 认证。' : '未检测到隔离 OpenClaw 登录状态。'} OAuth 登录、刷新和注销由隔离网关管理。</p></div>`;
}

function bindDetail() {
  const form = $('#models-detail');
  const mode = $('[name="auth_mode"]', form);
  const key = $('.models-key', form);
  if (mode && key) mode.onchange = () => { key.hidden = mode.value !== 'api_key'; $('.models-env-info', form).hidden = mode.value !== 'env'; };
  const test = $('[data-model-action="test"]', form);
  if (test) test.onclick = async () => {
    try { await api('provider-settings/test', 'POST', { active, ...Object.fromEntries(new FormData(form)) }); toast('连接测试完成'); } catch (error) { toast(error.message); }
  };
  const refresh = $('[data-model-action="ollama-refresh"]', form);
  if (refresh) refresh.onclick = async () => { current.ollama_models = (await api('provider-settings/ollama-models?force=1')).models; ollamaChecked = true; form.innerHTML = detailMarkup(profile(active)); bindDetail(); };
  const clear = $('[data-action="clearProviderKey"]', form);
  if (clear) clear.onclick = async () => { if (!confirm('清除当前连接凭据？')) return; current = await api('provider-settings', 'PUT', { active, api_key: '', clear_api_key: true }); renderModels(); };
  const remove = $('[data-action="deleteProvider"]', form);
  if (remove) remove.onclick = async () => { if (!confirm('删除当前自定义连接？')) return; current = await api(`provider-settings/connections/${active}`, 'DELETE'); active = current.active; renderModels(); };
}

function modelsPageMarkup(data, selected) {
  const items = Object.values(data.providers || {}).filter((item) => item.id !== 'custom' || item.base_url || item.model || item.auth?.configured);
  return h`<div class="models-page"><div class="models-summary panel"><div><small>当前默认连接</small><strong>${profile(selected).label} · ${profile(selected).model || '无需模型'}</strong><span>配置来源 · ${sourceLabel()}</span></div><div class="models-gateway">${gatewayState()}</div><button class="bare compact" data-model-action="status">重新检测网关</button></div><div class="models-layout"><aside class="models-sidebar panel"><div class="models-sidebar-head"><div><h2>服务连接</h2><p>${items.length} 个连接</p></div></div><div class="models-provider-list">${groups().map((group) => h`<h3>${group.title}</h3>${group.items.map((item) => h`<button type="button" class="models-provider ${item.id === selected ? 'selected' : ''}" data-model-provider="${item.id}"><span class="provider-state ${item.auth?.configured ? 'ready' : ''}"></span><span><strong>${item.label}</strong><small>${item.source === 'user' ? '自定义连接' : item.kind === 'local' ? '零模型运行' : item.kind === 'ollama' ? 'Ollama 模型目录' : statusFor(item.id)}</small></span></button>`)}`)}</div></aside><section class="models-detail panel" id="models-detail">${detailMarkup(profile(selected))}</section></div></div>`;
}

function renderModels() {
  page.innerHTML = title('模型与服务', '管理本地规则、本机 Ollama 模型与在线兼容服务，目录与凭据分离保存。', adminWritable() ? action('#models/add','添加服务','plus','primary') : '') + modelsPageMarkup(current, active);
  bindModelsPage();
}

function bindModelsPage() {
  page.querySelectorAll('[data-model-provider]').forEach((button) => button.onclick = async () => { active = button.dataset.modelProvider; current = await api('provider-settings'); renderModels(); });
  page.querySelectorAll('[data-model-action="status"]').forEach((button) => button.onclick = async () => { current.gateway = await api('provider-settings/status?force=1'); syncModelsChrome(); });
  bindDetail();
  if (active === 'ollama' && !ollamaChecked) {
    api('provider-settings/ollama-models').then((data) => {
      current.ollama_models = data.models;
      ollamaChecked = true;
      $('#models-detail').innerHTML = detailMarkup(profile(active));
      bindDetail();
    }).catch(() => { ollamaChecked = true; });
  }
  api('provider-settings/status').then((status) => { current.gateway = status; syncModelsChrome(); }).catch(() => {});
}

export async function modelsPage(add = false) {
  current = await api('provider-settings');
  active = current.active || 'local';
  if (add) return addProviderPage(current);
  renderModels();
}

async function addProviderPage(data) {
  const templates = (data.catalog?.templates || []).filter((item) => item.kind === 'online');
  page.innerHTML = title('添加服务', '创建任意兼容服务连接，测试通过后保存到本机目录。', action('#models','返回模型与服务','right','bare')) + h`<div class="models-add-page"><section class="models-add-hero"><small>可扩展连接</small><h2>添加一个模型服务</h2><p>模板只预填字段，自定义连接不需要修改文件或更新软件。</p></section><div class="models-template-grid">${templates.filter((item) => item.id !== 'custom').map((item) => h`<button class="models-template" data-template="${item.id}"><strong>${item.label}</strong><span>${item.api}</span></button>`)}<button class="models-template selected" data-template="custom"><strong>自定义兼容服务</strong><span>自己填写协议和地址</span></button></div><form id="models-add-form" class="panel models-add-form"><div class="models-fields"><label>服务名称<input name="label" placeholder="例如 公司内部模型"></label><label>API 协议<select name="api"><option value="openai-completions">OpenAI Chat Completions</option><option value="openai-responses">OpenAI Responses</option><option value="anthropic-messages">Anthropic Messages</option></select></label><label>API 地址<input name="base_url" placeholder="https://api.example.com/v1"></label><label>模型名称<input name="model" placeholder="例如 deepseek-chat"></label><label>认证方式<select name="auth_mode"><option value="api_key">API Key</option><option value="env">进程环境变量</option></select></label><label class="models-key">API Key<input name="api_key" type="password" placeholder="输入新的 API Key"></label></div><div class="models-env-info" hidden>读取 <code>OFFICE_API_KEY</code>、<code>OFFICE_BASE_URL</code>、<code>OFFICE_MODEL</code>。</div><p id="models-add-status" class="provider-status"></p><div class="models-form-actions"><a href="#models" class="bare">取消</a><button class="primary" type="submit">测试并添加</button></div></form></div>`;
  const form = $('#models-add-form');
  form.querySelector('[name="auth_mode"]').onchange = () => { $('.models-key', form).hidden = form.auth_mode.value !== 'api_key'; $('.models-env-info', form).hidden = form.auth_mode.value !== 'env'; };
  form.onsubmit = async (event) => { event.preventDefault(); const body = { active: newConnectionId(), label: form.label.value.trim(), api: form.api.value, base_url: form.base_url.value.trim(), model: form.model.value.trim(), auth_mode: form.auth_mode.value, api_key: form.api_key.value }; try { await api('provider-settings/test','POST',body); await api('provider-settings/connections','POST',body); location.hash='#models'; } catch (error) { $('#models-add-status').textContent=error.message; } };
}

export function providerSettings() { location.hash = '#models'; }

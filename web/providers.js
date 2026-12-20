import { $, h, btn, dialog, modal, api, problem, toast, icon } from './ui.js';
import { session } from './session.js';

let current;
let active;
let ollamaChecked = false;

function profile(id) {
  return { ...(current?.providers?.[id] || {}), id, label: current?.providers?.[id]?.label || id };
}

function providerGroups() {
  const items = Object.values(current?.providers || {}).filter(
    (item) => item.id !== 'custom' || item.auth?.configured || item.base_url || item.model,
  );
  const local = ['local', 'ollama']
    .map((id) => items.find((item) => item.id === id))
    .filter(Boolean);
  return [
    { title: '本地引擎', items: local },
    { title: '云端服务商', items: items.filter((item) => item.kind === 'online') },
  ].filter((group) => group.items.length);
}

function formValue() {
  const form = $('#provider-form', modal);
  const item = profile(active);
  return {
    active,
    api: form.api?.value || item.api || 'none',
    base_url: form.base_url?.value.trim() || item.base_url || '',
    model: form.model?.value.trim() || item.model || '',
    api_key: form.api_key?.value || '',
    auth_mode: form.auth_mode?.value || item.auth_mode || (item.kind === 'online' ? 'api_key' : 'none'),
    clear_api_key: false,
  };
}

function gatewayState() {
  const gateway = current.gateway || {};
  return gateway.available
    ? h`<span class="provider-dot live"></span>网关运行中 · ${gateway.model || '模型已配置'}`
    : h`<span class="provider-dot"></span>网关未运行`;
}

function statusFor(id) {
  const item = profile(id);
  return item.auth?.configured ? item.auth.source || '已配置' : '未配置';
}

function sourceLabel() {
  return current.source === 'saved' ? '本机目录' : current.source === 'environment' ? '进程环境变量' : '默认目录';
}

function gatewayMismatch() {
  return current.gateway?.available && current.providers?.[active]?.model && current.gateway.model !== current.providers[active].model;
}

function syncProviderChrome() {
  const item = profile(active);
  const strip = $('.provider-status-strip', modal);
  if (strip) {
    const main = strip.firstElementChild;
    const strong = main?.querySelector('strong');
    const source = main?.querySelector('span');
    if (strong) strong.textContent = `${item.label} · ${item.model || '无需模型'}`;
    if (source) source.textContent = `配置来源 · ${sourceLabel()}`;
    const gateway = $('.gateway-state', strip);
    if (gateway) gateway.innerHTML = gatewayState();
  }
  modal.querySelectorAll('[data-provider-id]').forEach((button) => {
    const id = button.dataset.providerId;
    const value = profile(id);
    const selected = id === active;
    button.classList.toggle('selected', selected);
    button.setAttribute('aria-current', String(selected));
    button.querySelector('.provider-state')?.classList.toggle('active', selected);
    button.querySelector('.provider-state')?.classList.toggle('ready', Boolean(value.auth?.configured));
    const small = button.querySelector('small');
    if (small) small.textContent = value.source === 'user' ? '自定义连接' : value.kind === 'local' ? '零模型运行' : value.kind === 'ollama' ? 'Ollama 模型目录' : statusFor(id);
  });
  const warning = $('#provider-gateway-warning', modal);
  if (gatewayMismatch()) {
    if (warning) warning.hidden = false;
    else $('#provider-form', modal)?.insertAdjacentHTML('beforebegin', '<div id="provider-gateway-warning" class="provider-warning">已保存配置与正在运行的网关不一致，重启网关后才会使用新的模型。</div>');
  } else if (warning) warning.remove();
}

function newConnectionId() {
  return `custom-${crypto.randomUUID().replaceAll('-', '').slice(0, 10)}`;
}

function openAddProvider() {
  const templates = (current.catalog?.templates || []).filter((item) => item.kind === 'online');
  dialog('添加服务', h`<div class="add-provider-layout"><section class="add-provider-intro"><span class="provider-panel-icon">${icon('plus')}</span><div><small class="provider-kicker">可扩展连接</small><h3>添加一个模型服务</h3><p>兼容 OpenAI 或 Anthropic 的服务可以直接添加。服务商模板只是帮你预填字段，连接会保存到本机目录。</p></div></section><div class="template-picker"><div class="provider-section-head"><div><strong>从模板开始</strong><small>也可以选择“自定义兼容服务”</small></div></div><div class="template-grid">${templates.filter((item) => item.id !== 'custom').map((item) => h`<button type="button" class="template-card" data-template="${item.id}"><strong>${item.label}</strong><small>${item.api === 'anthropic-messages' ? 'Anthropic Messages' : item.api === 'openai-responses' ? 'OpenAI Responses' : 'OpenAI-compatible'}</small></button>`)}<button type="button" class="template-card selected" data-template="custom"><strong>自定义兼容服务</strong><small>自己填写协议、地址和模型</small></button></div></div><form id="add-provider-form" class="provider-panel-card add-provider-form"><div class="provider-fields"><label>服务名称<input name="label" placeholder="例如 公司内部模型" autocomplete="off"></label><label>API 协议<select name="api"><option value="openai-completions">OpenAI Chat Completions</option><option value="openai-responses">OpenAI Responses</option><option value="anthropic-messages">Anthropic Messages</option></select></label><label>API 地址<input name="base_url" placeholder="https://api.example.com/v1" autocomplete="url"></label><label>模型名称<input name="model" placeholder="例如 deepseek-chat" autocomplete="off"></label><label>认证方式<select name="auth_mode"><option value="api_key">API Key</option><option value="env">进程环境变量</option></select></label><label class="auth-key-field">API Key <span class="label-note">只保存在本机认证目录</span><input name="api_key" type="password" placeholder="输入新的 API Key" autocomplete="new-password"></label></div><div class="provider-env-info" data-env-info hidden><strong>进程环境变量</strong><p>读取 <code>OFFICE_API_KEY</code>、<code>OFFICE_BASE_URL</code>、<code>OFFICE_MODEL</code>。当前进程：${current.source === 'environment' ? '已检测到匹配配置' : '未检测到匹配配置'}。</p></div><p id="add-provider-status" class="provider-status" role="status"></p><div class="provider-footer"><small>测试只请求模型目录，不生成报告。连接 ID 会自动生成，之后可以在控制台继续编辑。</small><div class="actions">${btn('cancelAddProvider', '取消', 'close', 'bare')}${btn('createProvider', '测试并添加', 'check', 'primary')}</div></div></form></div>`, true);
  const form = $('#add-provider-form', modal);
  const status = $('#add-provider-status', modal);
  bindAuthMode(form);
  const applyTemplate = (id) => {
    const item = templates.find((template) => template.id === id) || templates.find((template) => template.id === 'custom');
    if (!item) return;
    form.label.value = id === 'custom' ? '' : item.label;
    form.api.value = item.api || 'openai-completions';
    form.base_url.value = item.base_url || '';
    form.model.value = item.model || '';
    modal.querySelectorAll('[data-template]').forEach((button) => button.classList.toggle('selected', button.dataset.template === id));
  };
  modal.querySelectorAll('[data-template]').forEach((button) => { button.onclick = () => applyTemplate(button.dataset.template); });
  $('[data-action="cancelAddProvider"]', modal).onclick = () => providerSettings();
  $('[data-action="createProvider"]', modal).onclick = async () => {
    const button = $('[data-action="createProvider"]', modal);
    const body = {
      active: newConnectionId(),
      label: form.label.value.trim(),
      api: form.api.value,
      base_url: form.base_url.value.trim(),
      model: form.model.value.trim(),
      auth_mode: form.auth_mode.value,
      api_key: form.api_key.value,
    };
    if (!body.label || !body.base_url || !body.model) {
      status.textContent = '请填写服务名称、API 地址和模型名称。';
      status.dataset.state = 'error';
      return;
    }
    button.disabled = true;
    status.textContent = '正在测试服务目录…';
    status.dataset.state = 'loading';
    try {
      await api('provider-settings/test', 'POST', body);
      current = await api('provider-settings/connections', 'POST', body);
      active = body.active;
      toast('服务已添加并设为默认');
      await providerSettings();
    } catch (error) {
      status.textContent = `✕ ${error.message}`;
      status.dataset.state = 'error';
    } finally {
      button.disabled = false;
    }
  };
  applyReadOnly();
}

function applyReadOnly() {
  if (!session?.team || session.user?.admin) return;
  if (!$('#provider-readonly-note', modal)) {
    const notice = document.createElement('div');
    notice.id = 'provider-readonly-note';
    notice.className = 'provider-warning';
    notice.setAttribute('role', 'note');
    notice.textContent = '当前账号只能查看服务配置，只有团队管理员可以修改连接和测试凭据。';
    ($('#provider-panel', modal) || $('.add-provider-intro', modal))?.before(notice);
  }
  modal.querySelectorAll('#provider-panel input, #provider-panel select, #add-provider-form input, #add-provider-form select').forEach((field) => {
    field.disabled = true;
    field.title = '只有团队管理员可以修改';
  });
  modal.querySelectorAll('[data-template]').forEach((button) => {
    button.disabled = true;
    button.title = '只有团队管理员可以操作';
  });
  modal.querySelectorAll('[data-action="addProvider"], [data-action="createProvider"], [data-action="testProvider"], [data-action="refreshOllama"], [data-action="refreshOpenclaw"], [data-action="clearProviderKey"], [data-action="deleteProvider"], [data-action="saveProvider"]').forEach((button) => {
    button.disabled = true;
    button.title = '只有团队管理员可以操作';
  });
}

function draw() {
  const item = profile(active);
  const panel = $('#provider-panel', modal);
  if (!panel) return;
  const models = current.ollama_models || [];
  const modelRows = models.length
    ? h`<div class="provider-model-rows">${models.map((model) => h`<div class="provider-model-row ${model.supported ? '' : 'disabled'}"><span class="model-state ${model.supported ? 'ready' : ''}"></span><span><strong>${model.name}</strong><small>${model.remote ? '远程标识，不能用于本机建报' : model.supported ? 'completion · 可用于建报' : '缺少 completion 能力'}</small></span><code>${model.digest || '未读取摘要'}</code></div>`)}</div>`
    : h`<div class="provider-empty"><span class="provider-empty-icon">${icon('database')}</span><div><strong>${ollamaChecked ? '已检测 · 0 个模型' : '尚未读取本机模型目录'}</strong><small>${ollamaChecked ? '未检测到本机 Ollama 模型，请确认 Ollama 已启动并安装模型后重试。' : '点击“刷新目录”读取 Ollama 已安装模型。打开设置不会等待本机服务。'}</small></div></div>`;
  panel.innerHTML = item.kind === 'local'
    ? h`<section class="provider-panel-card provider-hero local-panel"><div class="provider-panel-head"><div class="provider-heading"><span class="provider-panel-icon">${icon('check')}</span><div><small class="provider-kicker">离线工作流</small><strong>本地规则</strong><p>统计、排版、人工审核和导出全部在本机完成。</p></div></div><span class="provider-chip ready">已就绪</span></div><div class="provider-stat-grid"><div><small>模型请求</small><strong>0</strong><span>本地规则处理</span></div><div><small>数据去向</small><strong>本机</strong><span>不发送报告资料</span></div><div><small>适合场景</small><strong>稳妥起草</strong><span>先核算，再编辑</span></div></div><div class="provider-info-box"><strong>当前流程</strong><p>应用会先生成可编辑大纲和统计依据。你可以在需要时切换到本机模型或在线服务，已保存的其他服务配置不会被删除。</p></div></section>`
    : item.kind === 'ollama'
      ? h`<section class="provider-panel-card provider-hero"><div class="provider-panel-head"><div class="provider-heading"><span class="provider-panel-icon">${icon('device')}</span><div><small class="provider-kicker">本机推理</small><strong>本机模型</strong><p>从本机 Ollama 读取模型，报告资料不会离开这台电脑。</p></div></div><div class="panel-actions">${btn('refreshOllama', '刷新目录', 'clock', 'bare compact')}${btn('testProvider', '测试连接', 'check', 'primary compact')}</div></div><div class="provider-fields single"><label>Ollama 地址<input name="base_url" value="${item.base_url || 'http://127.0.0.1:11434'}" readonly></label><label>用于建报的模型<select name="model">${models.length ? models.map((model) => h`<option value="${model.name}" ${model.name === item.model ? 'selected' : ''} ${model.supported ? '' : 'disabled'}>${model.name}${model.remote ? ' · 远程标识' : model.supported ? ' · completion' : ' · 不支持建报'}</option>`) : h`<option value="${item.model || ''}" selected>${item.model || '尚未选择模型'}</option>`}</select></label></div><div class="provider-section-head"><div><strong>本机模型目录</strong><small>${models.length ? `已发现 ${models.length} 个模型` : ollamaChecked ? '已检测 · 0 个模型' : '等待刷新'}</small></div></div>${modelRows}<small class="provider-footnote">只有具备 completion 能力且没有 remote_host 或 remote_model 标识的模型可以用于本机建报。</small></section>`
      : h`<section class="provider-panel-card provider-hero"><div class="provider-panel-head"><div class="provider-heading"><span class="provider-panel-icon">${icon('link')}</span><div><small class="provider-kicker">在线连接</small><strong>${item.label}</strong><p>连接目录与认证凭据分离保存。当前状态为 ${statusFor(active)}。</p></div></div><div class="panel-actions">${btn('testProvider', '测试连接', 'check', 'primary compact')}</div></div><div class="provider-section-head"><div><strong>连接设置</strong><small>先测试当前表单，再保存到本机目录</small></div></div><div class="provider-fields"><label>API 协议<select name="api"><option value="openai-completions" ${item.api === 'openai-completions' ? 'selected' : ''}>OpenAI Chat Completions</option><option value="openai-responses" ${item.api === 'openai-responses' ? 'selected' : ''}>OpenAI Responses</option><option value="anthropic-messages" ${item.api === 'anthropic-messages' ? 'selected' : ''}>Anthropic Messages</option></select></label><label>认证方式<select name="auth_mode"><option value="api_key" ${item.auth_mode === 'api_key' ? 'selected' : ''}>API Key</option><option value="env" ${item.auth_mode === 'env' ? 'selected' : ''}>进程环境变量</option><option value="oauth" ${item.auth_mode === 'oauth' ? 'selected' : ''} disabled>OpenClaw 订阅状态（由隔离网关管理）</option></select></label><label>API 地址<input name="base_url" value="${item.base_url || ''}" placeholder="https://api.example.com/v1" autocomplete="url"></label><label>模型名称<input name="model" value="${item.model || ''}" placeholder="例如 DeepSeek-Flash" autocomplete="off"></label><label class="auth-key-field">API Key <span class="label-note">保存在本机 auth.json，页面不回显</span><input name="api_key" type="password" placeholder="输入新的 API Key" autocomplete="new-password"></label></div><div class="provider-env-info" data-env-info hidden><strong>进程环境变量</strong><p>读取 <code>OFFICE_API_KEY</code>、<code>OFFICE_BASE_URL</code>、<code>OFFICE_MODEL</code>。当前进程：${item.auth?.configured && item.auth?.mode === 'env' ? '已检测到匹配配置' : '未检测到匹配配置'}。</p></div><div class="provider-danger-actions">${item.auth?.configured ? btn('clearProviderKey', '清除已保存凭据', 'close', 'text-danger compact') : ''}${item.source === 'user' ? btn('deleteProvider', '删除连接', 'close', 'text-danger compact') : ''}</div><div class="provider-info-box"><div class="provider-info-head"><strong>隔离认证状态</strong>${btn('refreshOpenclaw', '刷新状态', 'clock', 'bare compact')}</div><p>${current.openclaw_auth?.available ? '已发现 ' + current.openclaw_auth.providers.join('、') : '未检测到隔离 OpenClaw 登录状态'}。OAuth 登录、刷新和注销仍由隔离网关原生处理。</p><code class="provider-command">OPENCLAW_STATE_DIR=.runtime/team openclaw models auth login --provider ${active}</code></div></section>`;
  wirePanel();
  applyReadOnly();
}

async function loadOllamaModels(silent = false) {
  const refresh = $('[data-action="refreshOllama"]', modal);
  if (refresh) refresh.disabled = true;
  try {
    current.ollama_models = (await api('provider-settings/ollama-models')).models;
    ollamaChecked = true;
    draw();
    if (!silent) {
      const status = $('#provider-status', modal);
      status.textContent = current.ollama_models.length ? `检测到 ${current.ollama_models.length} 个本机模型。` : '没有检测到本机模型。';
      status.dataset.state = current.ollama_models.length ? 'success' : 'error';
    }
  } catch (error) {
    ollamaChecked = true;
    if (!silent) {
      const status = $('#provider-status', modal);
      status.textContent = error.message;
      status.dataset.state = 'error';
    }
  } finally {
    const next = $('[data-action="refreshOllama"]', modal);
    if (next) next.disabled = false;
  }
}

function bindAuthMode(form = $('#provider-form', modal)) {
  const mode = form?.querySelector('[name="auth_mode"]');
  const key = form?.querySelector('.auth-key-field');
  if (!mode || !key) return;
  const info = form?.querySelector('[data-env-info]');
  const update = () => {
    key.hidden = mode.value !== 'api_key';
    if (info) info.hidden = mode.value !== 'env';
  };
  mode.addEventListener('change', update);
  update();
}

function wirePanel() {
  bindAuthMode();
  const refreshAuth = $('[data-action="refreshOpenclaw"]', modal);
  if (refreshAuth) refreshAuth.onclick = async () => {
    refreshAuth.disabled = true;
    try {
      current = await api('provider-settings');
      draw();
      syncProviderChrome();
      const status = $('#provider-status', modal);
      status.textContent = '隔离认证状态已刷新。';
      status.dataset.state = 'success';
    } catch (error) {
      problem(error);
    } finally {
      const next = $('[data-action="refreshOpenclaw"]', modal);
      if (next) next.disabled = false;
    }
  };
  const test = $('[data-action="testProvider"]', modal);
  if (test) test.onclick = async () => {
    test.disabled = true;
    const status = $('#provider-status', modal);
    status.textContent = '正在测试连接…';
    status.dataset.state = 'loading';
    try {
      const result = await api('provider-settings/test', 'POST', formValue());
      status.textContent = `✓ ${result.message}`;
      status.dataset.state = 'success';
    } catch (error) {
      status.textContent = `✕ ${error.message}`;
      status.dataset.state = 'error';
    } finally {
      test.disabled = false;
    }
  };
  const refresh = $('[data-action="refreshOllama"]', modal);
  if (refresh) refresh.onclick = () => loadOllamaModels();
  const remove = $('[data-action="deleteProvider"]', modal);
  if (remove) remove.onclick = async () => {
    if (!confirm(`删除「${profile(active).label}」连接？这会同时删除本机保存的凭据。`)) return;
    remove.disabled = true;
    try {
      current = await api(`provider-settings/connections/${encodeURIComponent(active)}`, 'DELETE');
      active = current.active || 'local';
      await providerSettings();
    } catch (error) {
      problem(error);
      remove.disabled = false;
    }
  };
  const clear = $('[data-action="clearProviderKey"]', modal);
  if (clear) clear.onclick = async () => {
    if (!confirm('清除该服务商的本机凭据？')) return;
    clear.disabled = true;
    try {
      current = await api('provider-settings', 'PUT', { ...formValue(), api_key: '', clear_api_key: true });
      draw();
      syncProviderChrome();
      $('#provider-status', modal).textContent = '已清除该服务商凭据。';
    } catch (error) {
      problem(error);
    } finally {
      clear.disabled = false;
    }
  };
}

export async function providerSettings() {
  current = await api('provider-settings');
  active = current.active || 'local';
  dialog('模型控制台', h`<div class="provider-status-strip"><div><small>当前默认连接</small><strong>${profile(active).label} · ${profile(active).model || '无需模型'}</strong><span>配置来源 · ${sourceLabel()}</span></div><div class="gateway-state">${gatewayState()}</div></div>${gatewayMismatch() ? h`<div id="provider-gateway-warning" class="provider-warning">已保存配置与正在运行的网关不一致，重启网关后才会使用新的模型。</div>` : ''}<form id="provider-form" class="provider-layout"><aside class="provider-sidebar" aria-label="服务商列表"><div class="provider-sidebar-head"><div><strong>服务连接</strong><small>${Object.values(current.providers || {}).filter((item) => item.id !== 'custom' || item.auth?.configured || item.base_url || item.model).length} 个连接</small></div>${btn('addProvider', '添加服务', 'plus', 'compact')}</div><div class="provider-nav-list">${providerGroups().map((group) => h`<div class="provider-group-title">${group.title}</div>${group.items.map((item) => h`<button type="button" class="provider-nav ${active === item.id ? 'selected' : ''}" data-provider-id="${item.id}" aria-current="${active === item.id ? 'true' : 'false'}"><span class="provider-state ${item.auth?.configured ? 'ready' : ''} ${active === item.id ? 'active' : ''}"></span><span><strong>${item.label || item.id}</strong><small>${item.source === 'user' ? '自定义连接' : item.kind === 'local' ? '零模型运行' : item.kind === 'ollama' ? 'Ollama 模型目录' : statusFor(item.id)}</small></span></button>`)}`)}</div></aside><main class="provider-main"><div id="provider-panel"></div><p id="provider-status" class="provider-status" role="status"></p><div class="provider-footer"><small>保存连接后，在线网关需要重启。密钥只保存在本机认证目录。</small><div class="actions">${btn('closeProvider', '取消', 'close', 'bare')}${btn('saveProvider', '保存为默认连接', 'save', 'primary')}</div></div></main></form>`, true);
  for (const button of modal.querySelectorAll('[data-provider-id]')) button.onclick = () => {
    active = button.dataset.providerId;
    const status = $('#provider-status', modal);
    if (status) { status.textContent = ''; delete status.dataset.state; }
    draw();
    syncProviderChrome();
    if (active === 'ollama' && !current.ollama_models.length) loadOllamaModels(true);
    for (const item of modal.querySelectorAll('[data-provider-id]')) {
      const selected = item.dataset.providerId === active;
      item.classList.toggle('selected', selected);
      item.setAttribute('aria-current', String(selected));
      item.querySelector('.provider-state')?.classList.toggle('active', selected);
    }
  };
  draw();
  if (active === 'ollama') loadOllamaModels(true);
  $('[data-action="addProvider"]', modal).onclick = openAddProvider;
  $('[data-action="closeProvider"]', modal).onclick = () => modal.close();
  $('[data-action="saveProvider"]', modal).onclick = async () => {
    const button = $('[data-action="saveProvider"]', modal); button.disabled = true;
    try { current = await api('provider-settings', 'PUT', formValue()); toast('模型服务配置已保存'); modal.close(); }
    catch (error) { problem(error); }
    finally { button.disabled = false; }
  };
}

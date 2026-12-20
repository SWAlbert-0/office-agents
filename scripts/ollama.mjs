// Project-local smoke tests. Never pull weights, read .env, forward API keys or send office files.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { request } from 'node:http';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const defaultChatModel = 'qwen3.5:4b';
export function configuredChatModel(environment = process.env) {
  try {
    const root = environment.OFFICE_API_DIR || '.runtime/api';
    const value = JSON.parse(readFileSync(join(root, 'models.json'), 'utf8'));
    const profile = value?.providers?.ollama;
    if (profile?.kind === 'ollama' && typeof profile.model === 'string' && /^[A-Za-z0-9._:/-]{1,120}$/.test(profile.model)) {
      return profile.model;
    }
    const legacy = JSON.parse(readFileSync(join(root, 'provider-settings.json'), 'utf8'));
    if (legacy?.provider === 'ollama' && typeof legacy.model === 'string' && /^[A-Za-z0-9._:/-]{1,120}$/.test(legacy.model)) {
      return legacy.model;
    }
  } catch {
    /* Use the recommended local model when no local provider profile exists. */
  }
  return environment.OFFICE_OLLAMA_MODEL || defaultChatModel;
}
export const chatModel = configuredChatModel();
const embeddingModel = 'bge-m3:latest';
const host = '127.0.0.1';
const port = 11434;
const context = 16384;

function api(path, data) {
  return new Promise((resolve, reject) => {
    const body = data ? JSON.stringify(data) : '';
    const req = request(
      {
        host,
        port,
        path,
        method: data ? 'POST' : 'GET',
        agent: false,
        headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
        signal: AbortSignal.timeout(data && path !== '/api/show' ? 90000 : 5000),
      },
      (res) => {
        const chunks = [];
        let size = 0;
        res.on('data', (chunk) => {
          size += chunk.length;
          if (size > 4 * 1024 * 1024) res.destroy(Error('Oversized Ollama response'));
          else chunks.push(chunk);
        });
        res.on('error', reject);
        res.on('end', () => {
          if (res.statusCode !== 200) return reject(Error(`Local Ollama ${path} HTTP ${res.statusCode}`));
          try {
            resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')));
          } catch {
            reject(Error('Invalid local Ollama JSON'));
          }
        });
      },
    );
    req.on('error', reject);
    req.end(body);
  });
}

export function checkInstalled(name, tag, details, capabilities) {
  if (
    ![chatModel, embeddingModel].includes(name) ||
    tag?.name !== name ||
    tag.model !== name ||
    !Number.isSafeInteger(tag.size) ||
    tag.size < 100_000_000 ||
    !/^[a-f0-9]{64}$/.test(tag.digest) ||
    tag.remote_host ||
    tag.remote_model ||
    details?.remote_host ||
    details?.remote_model ||
    !Array.isArray(details?.capabilities) ||
    !capabilities.every((c) => details.capabilities.includes(c))
  ) {
    throw Error(
      `Local weights or required capabilities unavailable for ${name === chatModel ? 'chat' : 'embedding'}`,
    );
  }
  return { model: name, digest: tag.digest, bytes: tag.size, capabilities };
}

async function installed(name, capabilities) {
  const tag = (await api('/api/tags')).models.find((v) => v.name === name);
  if (!tag) throw Error(`Missing local weights for ${name}. No download attempted.`);
  const details = await api('/api/show', { model: name });
  return checkInstalled(name, tag, details, capabilities);
}

export async function localProvider() {
  await installed(chatModel, ['completion', 'tools']);
  return {
    baseUrl: `http://${host}:${port}`,
    api: 'ollama',
    apiKey: 'ollama-local',
    models: [
      {
        id: chatModel,
        name: chatModel,
        contextWindow: context,
        contextTokens: context,
        maxTokens: 2048,
        reasoning: false,
        params: { num_ctx: context, think: false, temperature: 0, keep_alive: '30s' },
      },
    ],
  };
}

const cases = [
  [
    'attendance',
    '本季度各月应到与实到人日分别为 200 和 197、190 和 185、210 和 206。按季度总人日计算出勤率。',
    { numerator: 588, denominator: 600, percent: 98 },
  ],
  [
    'survey',
    '回收 11 份问卷，1 份空白，8 份满意。排除空白后计算满意度。',
    { numerator: 8, denominator: 10, percent: 80 },
  ],
  [
    'mixed',
    '回收 42 份问卷，2 份空白，34 份满意。排除空白后计算满意度。',
    { numerator: 34, denominator: 40, percent: 85 },
  ],
];

function timing(res) {
  return {
    elapsed_ms: Math.round(res.total_duration / 1e6),
    load_ms: Math.round(res.load_duration / 1e6),
    prompt_tokens: res.prompt_eval_count,
    generated_tokens: res.eval_count,
  };
}

async function inference() {
  const model = await installed(chatModel, ['completion', 'tools']);
  const rows = [];
  for (const [name, prompt, expected] of cases) {
    const res = await api('/api/chat', {
      model: chatModel,
      stream: false,
      think: false,
      keep_alive: '15s',
      options: { temperature: 0, num_ctx: 4096, num_predict: 160 },
      messages: [
        {
          role: 'user',
          content: `${prompt}仅返回一个 JSON 对象。字段为 numerator（分子）、denominator（分母）和 percent（百分数，不带百分号）。全部为数字。`,
        },
      ],
    });
    const content = res.message?.content?.trim() || '';
    const fenced = /^```(?:json)?\s*([\s\S]*?)\s*```$/i.exec(content);
    let value;
    try {
      value = JSON.parse(fenced ? fenced[1] : content);
    } catch {
      /* Keep malformed replies out of evidence. */
    }
    const numbers = Object.fromEntries(
      Object.keys(expected)
        .filter((k) => Number.isFinite(value?.[k]))
        .map((k) => [k, value[k]]),
    );
    const matched = Object.entries(expected).every(([key, v]) => numbers[key] === v);
    const valid = value && Object.keys(value).length === 3 && Object.keys(numbers).length === 3;
    const status =
      !res.done || res.done_reason !== 'stop'
        ? 'incomplete'
        : !valid
          ? 'invalid_json_or_schema'
          : !matched
            ? 'wrong_values'
            : fenced
              ? 'markdown_fence'
              : 'verified';
    rows.push({
      name,
      ...timing(res),
      pass: status === 'verified',
      status,
      numbers,
      fenced: Boolean(fenced),
    });
  }
  const res = await api('/api/chat', {
    model: chatModel,
    stream: false,
    think: false,
    keep_alive: '15s',
    options: { temperature: 0, num_ctx: 4096, num_predict: 160 },
    messages: [
      { role: 'user', content: '请只调用一次 check_coverage 工具检查 2026Q2 的考勤月份覆盖，不要直接回答。' },
    ],
    tools: [
      {
        type: 'function',
        function: {
          name: 'check_coverage',
          description: '检查指定季度考勤数据覆盖情况',
          parameters: { type: 'object', properties: { period: { type: 'string' } }, required: ['period'] },
        },
      },
    ],
  });
  const calls = res.message?.tool_calls;
  const fn = calls?.[0]?.function;
  rows.push({
    name: 'tool_request_only',
    ...timing(res),
    pass:
      res.done === true &&
      calls?.length === 1 &&
      fn?.name === 'check_coverage' &&
      fn.arguments?.period === '2026Q2' &&
      Object.keys(fn.arguments).length === 1,
  });
  const loaded = (await api('/api/ps')).models.find((m) => m.digest === model.digest);
  return { ...model, context: 4096, resident_bytes: loaded?.size, vram_bytes: loaded?.size_vram, rows };
}

export function requestedCase(message, expected) {
  const fn = message?.tool_calls?.[0]?.function;
  if (
    message?.tool_calls?.length !== 1 ||
    fn?.name !== 'quarterly_metrics' ||
    !['tech', 'admin'].includes(expected) ||
    fn.arguments?.scenario !== expected ||
    Object.keys(fn.arguments).length !== 1
  )
    return null;
  return expected;
}

function readMetrics(scenario) {
  const root = fileURLToPath(new URL('../', import.meta.url));
  const python = join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const query =
    'import json,sys;from office_tools.data import collect;print(json.dumps(collect(sys.argv[1])["metrics"]))';
  const result = execFileSync(python, ['-B', '-X', 'utf8', '-c', query, scenario], {
    cwd: root,
    timeout: 15000,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const m = JSON.parse(result.toString('utf8'));
  return scenario === 'tech'
    ? { numerator: m.attended_days, denominator: m.expected_days, percent: m.attendance_rate }
    : { numerator: m.satisfied, denominator: m.responses, percent: m.satisfaction_rate };
}

// Two-round Ollama function calling using the course fixtures. No OpenClaw or team data here.
async function metrics() {
  const model = await installed(chatModel, ['completion', 'tools']);
  const rows = [];
  const tools = [
    {
      type: 'function',
      function: {
        name: 'quarterly_metrics',
        description: '读取指定课程场景的已核对季度比例。tech 为技术部出勤率，admin 为行政部满意度。',
        parameters: {
          type: 'object',
          properties: { scenario: { type: 'string', enum: ['tech', 'admin'] } },
          required: ['scenario'],
          additionalProperties: false,
        },
      },
    },
  ];
  const params = {
    model: chatModel,
    stream: false,
    think: false,
    keep_alive: '15s',
    options: { num_ctx: 4096, num_predict: 160, temperature: 0 },
  };
  for (const [i, scenario] of ['tech', 'admin'].entries()) {
    const topic = scenario === 'tech' ? '技术部第二季度出勤率' : '行政部第一季度满意度';
    const messages = [
      {
        role: 'user',
        content: `先调用一次 quarterly_metrics，查${topic}。根据工具结果输出一个仅含三个数字字段 numerator、denominator、percent 的 JSON 对象，禁止另行估算或调整口径。`,
      },
    ];
    const start = performance.now();
    const first = await api('/api/chat', { ...params, tools, messages });
    const selected = requestedCase(first.message, scenario);
    const row = { name: scenario, request: timing(first), executed: false, pass: false };
    rows.push(row);
    if (!selected || !first.done || first.done_reason !== 'stop') continue;
    const values = readMetrics(selected);
    const expected = cases[i][2];
    if (!Object.entries(expected).every(([k, v]) => v === values[k]))
      throw Error('Unexpected course fixture');
    row.executed = true;
    row.tool_values = values;
    messages.push(
      { role: 'assistant', content: '', tool_calls: first.message.tool_calls },
      { role: 'tool', tool_name: 'quarterly_metrics', content: JSON.stringify(values) },
    );
    const answer = await api('/api/chat', { ...params, messages, format: 'json' });
    let result;
    try {
      result = JSON.parse(answer.message.content);
    } catch {
      /* Strict failure. */
    }
    row.reply = timing(answer);
    row.elapsed_ms = Math.round(performance.now() - start);
    row.pass = Boolean(
      answer.done &&
      answer.done_reason === 'stop' &&
      result &&
      Object.keys(result).length === 3 &&
      Object.entries(expected).every(([k, v]) => result[k] === v),
    );
  }
  return { ...model, context: 4096, rows };
}

async function retrieval() {
  const model = await installed(embeddingModel, ['embedding']);
  const queries = ['工单超时', '出勤不足', '低分回访时限'];
  const candidates = [
    '服务请求的响应慢于约定标准，需要追踪延误原因。',
    '本月实到人日低于应到人日，请核对请假记录。',
    '对不满意的评价须在五个工作日内联系反馈人。',
    '本周已完成项目上线验收。',
    '下月办公用品采购计划待批准。',
  ];
  const res = await api('/api/embed', {
    model: embeddingModel,
    input: [...queries, ...candidates],
    truncate: false,
    keep_alive: '10s',
    options: { num_ctx: 2048 },
  });
  const vectors = res.embeddings;
  if (
    !Array.isArray(vectors) ||
    vectors.length !== queries.length + candidates.length ||
    !vectors.every((v) => v.length === 1024 && v.every(Number.isFinite))
  )
    throw Error('Invalid local embedding');
  const rows = queries.map((query, i) => {
    // Ollama's /api/embed returns unit vectors. Only emit scores and indices from this synthetic set.
    const scores = vectors
      .slice(queries.length)
      .map((v, j) => ({ index: j, score: v.reduce((s, x, k) => s + x * vectors[i][k], 0) }));
    scores.sort((a, b) => b.score - a.score);
    return {
      name: query,
      expected: i,
      top: scores[0].index,
      similarity: +scores[0].score.toFixed(4),
      pass: scores[0].index === i,
    };
  });
  return { ...model, dimensions: 1024, candidates, ...timing(res), rows };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const mode = process.argv[2];
    if (!['chat', 'embed', 'metrics'].includes(mode))
      throw Error('Usage: node scripts/ollama.mjs chat|embed|metrics');
    const version = (await api('/api/version')).version;
    const report = await { chat: inference, embed: retrieval, metrics }[mode]();
    console.log(JSON.stringify({ time: new Date().toISOString(), version, ...report }, null, 2));
    if (!report.rows.every((row) => row.pass)) process.exitCode = 1;
  } catch (err) {
    console.error('Local check failed:', err.code || err.message);
    process.exitCode = 1;
  }
}

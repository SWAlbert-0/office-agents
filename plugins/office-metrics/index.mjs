// No model-supplied file names, identifiers, URLs or SQL. Only the application's short-lived
// grant for the admitted receiver session can select input. Audit records live outside workspaces.
import { readFileSync, lstatSync, writeFileSync, realpathSync } from 'node:fs';
import { join, resolve } from 'node:path';

const definitions = {
  data: [
    'office_calculate',
    'Calculate approved attendance or satisfaction from the current task. No arguments.',
  ],
  checker: [
    'office_verify',
    'Recompute the current task independently. Compare draft percentages. Use the computed value for any correction. No arguments.',
  ],
};

function count(rows, verify) {
  if (
    !Array.isArray(rows) ||
    !rows.length ||
    rows.length > 5000 ||
    !rows.every(
      (r) => Array.isArray(r) && r.length === 2 && r.every(Number.isSafeInteger) && r[0] >= 0 && r[1] >= r[0],
    )
  )
    throw Error('Invalid rows');
  let numerator = 0,
    denominator = 0;
  if (verify) {
    // Verify from the authorized rows, without reading the other role's result or a draft total.
    denominator = rows.reduce((s, r) => s + r[1], 0);
    numerator = denominator - rows.reduce((s, r) => s + (r[1] - r[0]), 0);
  } else {
    for (const [actual, total] of rows) {
      numerator += actual;
      denominator += total;
    }
  }
  if (!denominator || !Number.isSafeInteger(denominator * 10000)) throw Error('Invalid denominator');
  // Match Python round(rate, 2). Exact binary ties like 3.125 go to the even cent.
  const rate = (100 * numerator) / denominator;
  const percent = (rate * 8) % 4 === 1 ? Math.floor(rate * 100) / 100 : Number(rate.toFixed(2));
  return { numerator, denominator, percent };
}

export function evaluate(input, role) {
  if (!Object.hasOwn(definitions, role) || !input?.measures || !Object.keys(input.measures).length)
    throw Error('Missing scope');
  const metrics = {};
  let status = 'ok';
  for (const [key, rows] of Object.entries(input.measures)) {
    if (!['attendance', 'surveys'].includes(key)) throw Error('Invalid metric');
    const value = count(rows, role === 'checker');
    if (role === 'checker') {
      const candidate = input.claims?.[key];
      if (!Array.isArray(candidate) || !candidate.every(Number.isFinite)) throw Error('Invalid candidates');
      if (!candidate.length || candidate.some((n) => n !== value.percent)) status = 'mismatch';
    }
    metrics[key] = value;
  }
  return { status, metrics };
}

export function bindTool(ctx, role, root = process.env.OPENCLAW_STATE_DIR) {
  if (
    !root ||
    ctx.agentId !== role ||
    !Object.hasOwn(definitions, role) ||
    !ctx.workspaceDir ||
    resolve(ctx.workspaceDir) !== resolve(root, role) ||
    typeof ctx.sessionKey !== 'string'
  )
    return null;
  const match = new RegExp(`^agent:${role}:office-([a-z0-9_-]{1,64}-[0-9]+-[01]-[0-9a-f]{6})$`).exec(
    ctx.sessionKey,
  );
  if (!match) return null;
  const [name, description] = definitions[role];
  const directory = join(root, 'metric-jobs');
  const stem = join(directory, match[1]);
  return {
    name,
    label: name,
    description,
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    async execute(_id, args) {
      try {
        if (!args || typeof args !== 'object' || Array.isArray(args) || Object.keys(args).length)
          throw Error();
        const file = stem + '.json';
        const stat = lstatSync(file);
        if (
          !stat.isFile() ||
          stat.size > 512 * 1024 ||
          realpathSync(file) !== join(realpathSync(root), 'metric-jobs', match[1] + '.json')
        )
          throw Error();
        const packet = JSON.parse(readFileSync(file, 'utf8'));
        if (
          packet.role !== role ||
          packet.step !== match[1] ||
          !Number.isFinite(packet.expires) ||
          packet.expires < Date.now()
        )
          throw Error();
        const result = evaluate(packet, role);
        const audit = JSON.stringify({ name, role, step: packet.step, ...result });
        try {
          writeFileSync(stem + '.result', audit, { flag: 'wx', mode: 0o600 });
        } catch (e) {
          if (e.code !== 'EEXIST' || readFileSync(stem + '.result', 'utf8') !== audit) throw e;
        }
        const problem = result.status === 'mismatch';
        const summary = problem
          ? '独立核算发现错误。必须退回（REJECT），更正时使用核定值，不能采用草稿里的错误数值。'
          : '核算完成，请继续检查其他要求。';
        const rates = Object.entries(result.metrics)
          .map(
            ([key, v]) =>
              `${key === 'attendance' ? '出勤率' : '满意度'}核定值 ${v.numerator}/${v.denominator}=${v.percent}%`,
          )
          .join('，');
        return {
          content: [{ type: 'text', text: `${summary}\n${rates}\n${JSON.stringify(result)}` }],
          details: result,
        };
      } catch {
        throw Error('No valid current office task for this tool.');
      }
    },
  };
}

export default {
  id: 'office-metrics',
  name: 'Office metrics',
  register(api) {
    for (const [role, [name]] of Object.entries(definitions)) {
      api.registerTool((ctx) => bindTool(ctx, role), { name, optional: true, workspaceAccess: 'execute' });
    }
    const instance = process.env.OFFICE_PLUGIN_INSTANCE;
    if (instance && /^[a-f0-9]{24}$/.test(instance) && process.env.OPENCLAW_STATE_DIR) {
      writeFileSync(join(process.env.OPENCLAW_STATE_DIR, 'metrics.ready'), instance, { mode: 0o600 });
    }
  },
};

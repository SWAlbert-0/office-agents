import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync, readFileSync } from 'node:fs';
import { resolve, join } from 'node:path';
import plugin, { bindTool, evaluate } from '../plugins/office-metrics/index.mjs';

const scope = 'trial-4-0-abcdef';
const sample = {
  role: 'checker',
  step: scope,
  expires: Date.now() + 60000,
  measures: { surveys: [[8, 10]] },
  claims: { surveys: [90] },
};
function context(root, role = 'checker', key = scope) {
  return { workspaceDir: join(root, role), agentId: role, sessionKey: `agent:${role}:office-${key}` };
}
function setup(t) {
  const base = resolve('.runtime');
  mkdirSync(base, { recursive: true });
  const root = mkdtempSync(join(base, 'metrics-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, 'metric-jobs'));
  const path = join(root, 'metric-jobs', scope);
  const grant = (d) => writeFileSync(path + '.json', JSON.stringify(d));
  grant(sample);
  return { root, grant, path };
}

test('only two explicitly allowed tools can be created for a matching role and admitted session', (t) => {
  const { root } = setup(t);
  const names = [];
  plugin.register({
    registerTool(_factory, opts) {
      assert.equal(opts.optional, true);
      names.push(opts.name);
    },
  });
  assert.deepEqual(names, ['office_calculate', 'office_verify']);
  for (const role of ['planner', 'writer', 'manager', 'data'])
    assert.equal(bindTool(context(root, role), 'checker', root), null);
  for (const key of ['../outside', 'trial-4-3-abcdef', 'trial-4-0-abc123/other', 'trial'])
    assert.equal(bindTool(context(root, 'checker', key), 'checker', root), null);
  assert.equal(bindTool({ ...context(root), workspaceDir: join(root, 'writer') }, 'checker', root), null);
});
test('grant scope, TTL, arbitrary parameters and replay cannot be overridden', async (t) => {
  const { root, grant, path } = setup(t);
  const tool = bindTool(context(root), 'checker', root);
  for (const args of [{ task: 'other' }, { path: 'outside' }, { metrics: {} }, null, []])
    await assert.rejects(tool.execute('call', args));
  for (const g of [
    { ...sample, expires: 0 },
    { ...sample, role: 'data' },
    { ...sample, step: 'other' },
  ]) {
    grant(g);
    await assert.rejects(tool.execute('call', {}));
  }
  grant(sample);
  await assert.rejects(
    bindTool(context(root, 'checker', 'trial-4-1-123456'), 'checker', root).execute('call', {}),
  );
  const result = await tool.execute('call', {});
  assert.equal(result.details.status, 'mismatch');
  assert.equal(result.details.metrics.surveys.percent, 80);
  assert.match(result.content[0].text, /REJECT/);
  assert.ok(!result.content[0].text.includes(scope));
  assert.equal(JSON.parse(readFileSync(path + '.result')).role, 'checker');
  assert.deepEqual(await tool.execute('repeat', {}), result);
  grant({ ...sample, claims: { surveys: [80] } });
  await assert.rejects(tool.execute('changed', {}));
});
test('numbers are recomputed independently, including decimal ties and absent claims', () => {
  for (const role of ['checker', 'data']) {
    const v = evaluate(
      {
        measures: {
          attendance: [
            [197, 200],
            [185, 190],
            [206, 210],
          ],
          surveys: [[1, 32]],
        },
        claims: { attendance: [98], surveys: [3.12] },
      },
      role,
    );
    assert.deepEqual(v.metrics.attendance, { numerator: 588, denominator: 600, percent: 98 });
    assert.equal(v.status, 'ok');
    assert.equal(v.metrics.surveys.percent, 3.12);
    for (const rows of [[[11, 10]], [[0, 0]], [[1.5, 2]], [['1', 2]], []])
      assert.throws(() => evaluate({ measures: { surveys: rows } }, role));
  }
  assert.equal(evaluate({ ...sample, claims: { surveys: [] } }, 'checker').status, 'mismatch');
});

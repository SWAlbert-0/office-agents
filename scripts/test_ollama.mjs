import assert from 'node:assert/strict';
import test from 'node:test';
import { chatModel, checkInstalled, requestedCase } from './ollama.mjs';

test('execute only the one permitted business tool with the requested scope', () => {
  const make = (scenario, extra = {}, name = 'quarterly_metrics') => ({
    tool_calls: [{ function: { name, arguments: { scenario, ...extra } } }],
  });
  assert.equal(requestedCase(make('tech'), 'tech'), 'tech');
  assert.equal(requestedCase(make('admin'), 'admin'), 'admin');
  for (const invalid of [
    make('admin'),
    make('tech', { path: 'other' }),
    make('tech', {}, 'other'),
    { tool_calls: [...make('tech').tool_calls, ...make('admin').tool_calls] },
    {},
    null,
  ]) {
    assert.equal(requestedCase(invalid, 'tech'), null);
  }
  assert.equal(requestedCase(make('other'), 'other'), null);
});

const tag = { name: chatModel, model: chatModel, digest: 'b'.repeat(64), size: 3324173934 };
const details = { capabilities: ['completion', 'tools'] };
const verify = (item, info = details) => checkInstalled(chatModel, item, info, ['completion', 'tools']);

test('requires a named local model with tool support', () => {
  assert.equal(verify(tag).model, chatModel);
  assert.throws(() => verify(undefined));
  assert.throws(() => verify(tag, { capabilities: ['completion'] }));
  assert.throws(() => verify({ ...tag, size: 0 }));
  assert.throws(() => verify({ ...tag, digest: 'invalid' }));
  assert.throws(() => verify({ ...tag, model: 'other' }));
});

test('rejects cloud aliases and remote metadata on either endpoint', () => {
  assert.throws(() => verify({ ...tag, name: chatModel + '-cloud' }));
  for (const key of ['remote_host', 'remote_model']) {
    assert.throws(() => verify({ ...tag, [key]: 'other' }));
    assert.throws(() => verify(tag, { ...details, [key]: 'other' }));
  }
});

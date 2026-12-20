import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { savedProvider } from '../scripts/provider-config.mjs';
import { configuredChatModel } from '../scripts/ollama.mjs';

function fixture(files) {
  const root = mkdtempSync(join(tmpdir(), 'office-provider-'));
  for (const [name, value] of Object.entries(files)) writeFileSync(join(root, name), JSON.stringify(value));
  return root;
}

test('saved provider uses models and auth without falling back to legacy', () => {
  const root = fixture({
    'models.json': {
      active: 'minimax',
      providers: {
        minimax: { kind: 'online', api: 'openai-completions', base_url: 'https://saved.example/v1', model: 'saved-model', auth_mode: 'api_key' },
      },
    },
    'auth.json': { profiles: {} },
    'provider-settings.json': {
      provider: 'online', base_url: 'https://legacy.example/v1', model: 'legacy-model', api_key: 'legacy-secret',
    },
  });
  assert.equal(savedProvider({ OFFICE_API_DIR: root }), null);
});

test('saved provider returns the isolated auth profile', () => {
  const root = fixture({
    'models.json': { active: 'minimax', providers: { minimax: { kind: 'online', base_url: 'https://saved.example/v1', model: 'saved-model' } } },
    'auth.json': { profiles: { minimax: { key: 'saved-secret' } } },
  });
  assert.deepEqual(savedProvider({ OFFICE_API_DIR: root }), {
    OFFICE_API_KEY: 'saved-secret', OFFICE_MODEL: 'saved-model', OFFICE_BASE_URL: 'https://saved.example/v1', OFFICE_API: 'openai-completions',
  });
});

test('missing models file keeps legacy compatibility', () => {
  const root = fixture({ 'provider-settings.json': { provider: 'online', base_url: 'https://legacy.example/v1', model: 'legacy-model', api_key: 'legacy-secret' } });
  assert.equal(savedProvider({ OFFICE_API_DIR: root }).OFFICE_MODEL, 'legacy-model');
});

test('env and oauth modes are explicit', () => {
  const envRoot = fixture({ 'models.json': { active: 'custom-id', providers: { 'custom-id': { kind: 'online', auth_mode: 'env' } } }, 'auth.json': { profiles: {} } });
  assert.equal(savedProvider({ OFFICE_API_DIR: envRoot, OFFICE_API_KEY: 'env', OFFICE_MODEL: 'env-model', OFFICE_BASE_URL: 'https://env.example/v1' }), null);
  const oauthRoot = fixture({ 'models.json': { active: 'minimax', providers: { minimax: { kind: 'online', auth_mode: 'oauth' } } }, 'auth.json': { profiles: {} } });
  assert.throws(() => savedProvider({ OFFICE_API_DIR: oauthRoot }), /OpenClaw OAuth/);
});

test('ollama model selection reads the ollama connection even when online is active', () => {
  const root = fixture({ 'models.json': { active: 'minimax', providers: { minimax: { kind: 'online', model: 'cloud-model' }, ollama: { kind: 'ollama', model: 'local-model:8b' } } } });
  assert.equal(configuredChatModel({ OFFICE_API_DIR: root }), 'local-model:8b');
});

import { readFileSync } from 'node:fs';
import { resolve, join } from 'node:path';

export function savedProvider(environment = process.env) {
  const dir = resolve(environment.OFFICE_API_DIR || '.runtime/api');
  const modelsPath = join(dir, 'models.json');
  try {
    const catalog = JSON.parse(readFileSync(modelsPath, 'utf8'));
    const id = catalog?.active;
    const profile = catalog?.providers?.[id];
    if (profile?.auth_mode === 'oauth') {
      throw Error('当前服务使用 OpenClaw OAuth。请先在隔离网关完成原生登录，再启动协作。');
    }
    if (profile?.auth_mode === 'env' || profile?.kind === 'local' || profile?.kind === 'ollama') return null;
    const auth = JSON.parse(readFileSync(join(dir, 'auth.json'), 'utf8'))?.profiles?.[id];
    if (
      profile?.kind === 'online' &&
      typeof profile.model === 'string' &&
      typeof profile.base_url === 'string' &&
      typeof auth?.key === 'string' &&
      profile.model.trim() && profile.base_url.trim() && auth.key.trim()
    ) {
      return {
        OFFICE_API_KEY: auth.key.trim(),
        OFFICE_MODEL: profile.model.trim(),
        OFFICE_BASE_URL: profile.base_url.trim(),
        OFFICE_API: profile.api || 'openai-completions',
      };
    }
    return null;
  } catch (error) {
    if (error?.message?.includes('OpenClaw OAuth')) throw error;
    if (error?.code !== 'ENOENT' || error?.path !== modelsPath) return null;
  }
  try {
    const legacy = JSON.parse(readFileSync(join(dir, 'provider-settings.json'), 'utf8'));
    if (legacy?.provider === 'online' && legacy.api_key && legacy.model && legacy.base_url) {
      return {
        OFFICE_API_KEY: legacy.api_key.trim(),
        OFFICE_MODEL: legacy.model.trim(),
        OFFICE_BASE_URL: legacy.base_url.trim(),
        OFFICE_API: legacy.api || 'openai-completions',
      };
    }
  } catch {
    return null;
  }
  return null;
}

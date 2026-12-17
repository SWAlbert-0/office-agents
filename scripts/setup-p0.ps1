$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    # Run the official package lifecycle only for OpenClaw, in an isolated prefix.
    & {
        $previousCache = $env:npm_config_cache
        $previousHome = $env:OPENCLAW_HOME
        try {
            $env:npm_config_cache = "$root\.runtime\npm-cache"
            $env:OPENCLAW_HOME = "$root\.runtime\install"
            if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'This local setup targets Windows x64. Use Compose on other platforms.' }
            npm install --prefix .runtime/node --ignore-scripts --no-audit --no-fund --save-exact node-win-x64@24.22.1
            if ($LASTEXITCODE) { throw 'Project Node installation failed' }
            npm install --prefix .runtime/openclaw-cli --ignore-scripts --no-audit --no-fund --save-exact openclaw@2026.12.14
            if ($LASTEXITCODE) { throw 'OpenClaw installation failed' }
            npm rebuild openclaw --prefix .runtime/openclaw-cli --no-audit --no-fund
            if ($LASTEXITCODE) { throw 'OpenClaw lifecycle failed' }
            & .\.runtime\node\node_modules\node-win-x64\bin\node.exe .runtime/openclaw-cli/node_modules/openclaw/openclaw.mjs --version
            if ($LASTEXITCODE) { throw 'OpenClaw CLI verification failed' }
        } finally {
            $env:npm_config_cache = $previousCache
            $env:OPENCLAW_HOME = $previousHome
        }
    }
} finally { Pop-Location }

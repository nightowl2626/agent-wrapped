"""Evidence-based technology extraction: literal mentions / command syntax with a source and excerpt.

No semantic inference: a technology is listed only when its name or a characteristic command appears
in a visible message or tool argument, and the evidence (source + excerpt) is stored in
session_technologies.evidence. A mention does not prove installation or use.
Shared helper: `extract(records)` takes (text, source) pairs; `technology_id(platform, name)` gives
the platform-prefixed id with the same recipe on every platform.
"""
from __future__ import annotations

import hashlib
import re

CATALOG = {
    'Python': ('language', r'\bPython(?:3)?\b|\bpython3?\s+-[mcI]\b'),
    'JavaScript': ('language', r'\b(?:JavaScript|JS)\b'),
    'TypeScript': ('language', r'\bTypeScript\b|\btsconfig\.json\b|\bnpx tsc\b'),
    'Rust': ('language', r'\bRust\b|\bCargo\.toml\b'),
    'Go': ('language', r'\bGolang\b|\bgo (?:run|build|test|mod)\b|\bgo\.mod\b'),
    'Java': ('language', r'\bJava\b(?!Script)'),
    'Kotlin': ('language', r'\bKotlin\b'),
    'Swift': ('language', r'\bSwift(?:UI)?\b'),
    'C#': ('language', r'\bC#(?!\w)|\.csproj\b'),
    'C++': ('language', r'\bC\+\+(?!\w)'),
    'Ruby': ('language', r'\bRuby\b|\bGemfile\b'),
    'PHP': ('language', r'\bPHP\b'),
    'SQL': ('language', r'\bSQL\b'),
    'PowerShell': ('shell', r'\b(?:PowerShell|pwsh)\b'),
    'Bash': ('shell', r'\bbash\b'),
    'React': ('framework', r'\bReact\b'),
    'React Native': ('framework', r'\bReact Native\b'),
    'Next.js': ('framework', r'\bNext\.?js\b'),
    'Vue': ('framework', r'\bVue(?:\.js)?\b'),
    'Svelte': ('framework', r'\bSvelte(?:Kit)?\b'),
    'Angular': ('framework', r'\bAngular\b'),
    'Expo': ('framework', r'\bExpo\b'),
    'Flask': ('framework', r'\bFlask\b'),
    'FastAPI': ('framework', r'\bFastAPI\b'),
    'Django': ('framework', r'\bDjango\b'),
    'Ruby on Rails': ('framework', r'\bRails\b'),
    'Tailwind CSS': ('framework', r'\bTailwind(?: CSS)?\b'),
    'Remotion': ('framework', r'\bRemotion\b'),
    'Vite': ('build_tool', r'\bVite\b'),
    'Node.js': ('runtime', r'\bNode\.?js\b'),
    'Deno': ('runtime', r'\bDeno\b'),
    'Bun': ('runtime', r'\bbun (?:run|install|test|x)\b'),
    'PostgreSQL': ('database', r'\b(?:PostgreSQL|Postgres)\b'),
    'MySQL': ('database', r'\bMySQL\b'),
    'SQLite': ('database', r'\bSQLite3?\b'),
    'MongoDB': ('database', r'\bMongoDB\b'),
    'Redis': ('database', r'\bRedis\b'),
    'Supabase': ('platform', r'\bSupabase\b'),
    'Firebase': ('platform', r'\bFirebase\b'),
    'Docker': ('infrastructure', r'\bDocker\b|\bDockerfile\b'),
    'Kubernetes': ('infrastructure', r'\b(?:Kubernetes|k8s|kubectl)\b'),
    'Terraform': ('infrastructure', r'\bTerraform\b'),
    'Google Cloud': ('cloud', r'\b(?:Google Cloud|GCP|gcloud)\b'),
    'Cloud Run': ('cloud_service', r'\bCloud Run\b'),
    'AWS': ('cloud', r'\b(?:AWS|Amazon Web Services)\b'),
    'Azure': ('cloud', r'\bAzure\b'),
    'Cloudflare': ('cloud', r'\bCloudflare\b|\bwrangler\b'),
    'Vercel': ('deployment', r'\bVercel\b'),
    'Netlify': ('deployment', r'\bNetlify\b'),
    'Hetzner': ('cloud', r'\bHetzner\b'),
    'Coolify': ('deployment', r'\bCoolify\b'),
    'GitHub': ('platform', r'\bGitHub\b|\bgithub\.com\b|\bgh (?:pr|repo|issue|run)\b'),
    'GitHub Actions': ('ci', r'\bGitHub Actions\b|\.github/workflows\b'),
    'Git': ('version_control', r'\bgit (?:status|diff|log|show|commit|add|push|pull|fetch|branch|switch|worktree)\b'),
    'pytest': ('testing', r'\bpytest\b'),
    'Jest': ('testing', r'\bJest\b'),
    'Vitest': ('testing', r'\bVitest\b'),
    'Playwright': ('testing', r'\bPlaywright\b'),
    'FFmpeg': ('media', r'\bFFmpeg\b'),
    'pandas': ('data', r'\bpandas\b'),
    'NumPy': ('data', r'\bNumPy\b'),
    'PyTorch': ('ml_framework', r'\b(?:PyTorch|torch)\b'),
    'TensorFlow': ('ml_framework', r'\bTensorFlow\b'),
    'ONNX': ('ml_runtime', r'\bONNX\b'),
    'llama.cpp': ('ml_runtime', r'\bllama\.cpp\b'),
    'Ollama': ('ml_runtime', r'\bOllama\b'),
    'vLLM': ('ml_runtime', r'\bvLLM\b'),
    'Hugging Face': ('platform', r'\bHugging ?Face\b|\bhuggingface\.co\b'),
    'RevenueCat': ('service', r'\bRevenueCat\b'),
    'Stripe': ('service', r'\bStripe\b'),
    'OAuth': ('protocol', r'\bOAuth(?:2(?:\.0)?)?\b'),
    'WebSocket': ('protocol', r'\bWebSockets?\b'),
    'GraphQL': ('protocol', r'\bGraphQL\b'),
    'OpenAI API': ('api', r'\bOpenAI API\b|\bapi\.openai\.com\b'),
    'Anthropic API': ('api', r'\bAnthropic API\b|\bapi\.anthropic\.com\b'),
    'MCP': ('protocol', r'\bModel Context Protocol\b|\bMCP server\b'),
    'uv': ('package_manager', r'\buv (?:run|sync|pip|tool|venv|add)\b'),
    'npm': ('package_manager', r'\bnpm (?:run|install|test|ci|exec)\b'),
    'pnpm': ('package_manager', r'\bpnpm\b'),
}
COMPILED = {name: (kind, re.compile(pattern, re.I | re.ASCII)) for name, (kind, pattern) in CATALOG.items()}
# Case-sensitive where the lowercase word is common English/other meaning.
for _n in ('Go', 'Java', 'Swift', 'Ruby', 'Expo', 'Vue', 'Angular', 'Vite', 'Ruby on Rails', 'Jest', 'SQL', 'Rust', 'React'):
    COMPILED[_n] = (CATALOG[_n][0], re.compile(CATALOG[_n][1], re.ASCII))
TRIGGERS = {name: [name.casefold()] for name in CATALOG}
TRIGGERS.update({
    'JavaScript': ['javascript', 'js'], 'TypeScript': ['typescript', 'tsconfig', 'npx tsc'], 'Rust': ['rust', 'cargo.toml'],
    'Go': ['golang', 'go ', 'go.mod'], 'C#': ['c#', '.csproj'], 'Ruby': ['ruby', 'gemfile'], 'PowerShell': ['powershell', 'pwsh'],
    'Next.js': ['next.js', 'nextjs'], 'Vue': ['vue'], 'Svelte': ['svelte'], 'Ruby on Rails': ['rails'], 'Tailwind CSS': ['tailwind'],
    'Node.js': ['node.js', 'nodejs'], 'Bun': ['bun '], 'PostgreSQL': ['postgres'], 'SQLite': ['sqlite'], 'Docker': ['docker'],
    'Kubernetes': ['kubernetes', 'k8s', 'kubectl'], 'Google Cloud': ['google cloud', 'gcp', 'gcloud'], 'AWS': ['aws', 'amazon web services'],
    'Cloudflare': ['cloudflare', 'wrangler'], 'GitHub': ['github', 'gh '], 'GitHub Actions': ['github actions', '.github/workflows'],
    'Git': ['git '], 'PyTorch': ['pytorch', 'torch'], 'Hugging Face': ['hugging face', 'huggingface'], 'OAuth': ['oauth'],
    'WebSocket': ['websocket'], 'OpenAI API': ['openai api', 'api.openai.com'], 'Anthropic API': ['anthropic api', 'api.anthropic.com'],
    'MCP': ['model context protocol', 'mcp server'],
})


def technology_id(platform: str, name: str) -> str:
    return f'{platform}:technology:' + hashlib.sha256(name.casefold().encode()).hexdigest()[:32]


def extract(records):
    """records: iterable of (text, source). Returns [{name, technology_type, evidence}] (first evidence per name)."""
    found = {}
    for text, source in records:
        text = text or ''
        lowered = text.casefold()
        for name, (kind, pattern) in COMPILED.items():
            if name in found or not any(t in lowered for t in TRIGGERS[name]):
                continue
            match = pattern.search(text)
            if match:
                found[name] = {'name': name, 'technology_type': kind, 'evidence': {
                    'kind': 'literal_mention_or_command', 'inferred': False, 'source': source,
                    'excerpt': text[max(0, match.start() - 35):match.end() + 65]}}
    return list(found.values())

"""Literal technology evidence extraction (same catalog and id recipe as the Codex pipeline); no semantic inference."""
import re
CATALOG={
 'Python':('language',r'\bPython(?:3)?\b|\bpython3?\s+-[mc]\b'),
 'JavaScript':('language',r'\b(?:JavaScript|JS)\b'),
 'TypeScript':('language',r'\bTypeScript\b|\btsconfig\.json\b|\bnpx tsc\b'),
 'Rust':('language',r'\bRust\b|\bCargo\.toml\b'),
 'C++':('language',r'\bC\+\+(?!\w)'),
 'PowerShell':('shell',r'\b(?:PowerShell|pwsh)\b'),
 'Bash':('shell',r'\bbash\b'),
 'React':('framework',r'\bReact\b'),
 'React Native':('framework',r'\bReact Native\b'),
 'Next.js':('framework',r'\bNext\.?js\b'),
 'Expo':('framework',r'\bExpo\b'),
 'Flask':('framework',r'\bFlask\b'),
 'FastAPI':('framework',r'\bFastAPI\b'),
 'Django':('framework',r'\bDjango\b'),
 'Node.js':('runtime',r'\bNode\.?js\b'),
 'PostgreSQL':('database',r'\b(?:PostgreSQL|Postgres)\b'),
 'SQLite':('database',r'\bSQLite3?\b'),
 'Supabase':('platform',r'\bSupabase\b'),
 'Firebase':('platform',r'\bFirebase\b'),
 'Redis':('database',r'\bRedis\b'),
 'Docker':('infrastructure',r'\bDocker\b|\bDockerfile\b'),
 'Kubernetes':('infrastructure',r'\b(?:Kubernetes|k8s)\b'),
 'Terraform':('infrastructure',r'\bTerraform\b'),
 'Google Cloud':('cloud',r'\b(?:Google Cloud|GCP|gcloud)\b'),
 'Cloud Run':('cloud_service',r'\bCloud Run\b'),
 'AWS':('cloud',r'\b(?:AWS|Amazon Web Services)\b'),
 'Azure':('cloud',r'\bAzure\b'),
 'Hetzner':('cloud',r'\bHetzner\b'),
 'Coolify':('deployment',r'\bCoolify\b'),
 'GitHub':('platform',r'\bGitHub\b|\bgithub\.com\b|\bgh (?:pr|repo|issue|run)\b'),
 'Git':('version_control',r'\bgit (?:status|diff|log|show|commit|add|push|pull|fetch|branch|switch|worktree)\b'),
 'pytest':('testing',r'\bpytest\b'),
 'Jest':('testing',r'\bJest\b'),
 'Vitest':('testing',r'\bVitest\b'),
 'Playwright':('testing',r'\bPlaywright\b'),
 'Tailwind CSS':('framework',r'\bTailwind(?: CSS)?\b'),
 'Remotion':('framework',r'\bRemotion\b'),
 'FFmpeg':('media',r'\bFFmpeg\b'),
 'PyTorch':('ml_framework',r'\b(?:PyTorch|torch)\b'),
 'TensorFlow':('ml_framework',r'\bTensorFlow\b'),
 'ONNX':('ml_runtime',r'\bONNX\b'),
 'llama.cpp':('ml_runtime',r'\bllama\.cpp\b'),
 'Ollama':('ml_runtime',r'\bOllama\b'),
 'vLLM':('ml_runtime',r'\bvLLM\b'),
 'Hugging Face':('platform',r'\bHugging ?Face\b|\bhuggingface\.co\b'),
 'RevenueCat':('service',r'\bRevenueCat\b'),
 'Stripe':('service',r'\bStripe\b'),
 'OAuth':('protocol',r'\bOAuth(?:2(?:\.0)?)?\b'),
 'WebSocket':('protocol',r'\bWebSockets?\b'),
 'OpenAI API':('api',r'\bOpenAI API\b|\bapi\.openai\.com\b'),
 'Anthropic API':('api',r'\bAnthropic API\b|\bapi\.anthropic\.com\b'),
 'uv':('package_manager',r'\buv (?:run|sync|pip|tool|venv)\b'),
 'npm':('package_manager',r'\bnpm (?:run|install|test|ci|exec)\b'),
 'pnpm':('package_manager',r'\bpnpm\b'),
}
COMPILED={name:(kind,re.compile(pattern,re.I|re.ASCII)) for name,(kind,pattern) in CATALOG.items()}
TRIGGERS={name:[name.casefold()] for name in CATALOG}
TRIGGERS.update({'JavaScript':['javascript','js'],'TypeScript':['typescript','tsconfig','npx tsc'],'Rust':['rust','cargo.toml'],'PowerShell':['powershell','pwsh'],'Next.js':['next.js','nextjs'],'Node.js':['node.js','nodejs'],'PostgreSQL':['postgres'],'SQLite':['sqlite'],'Docker':['docker'],'Kubernetes':['kubernetes','k8s'],'Google Cloud':['google cloud','gcp','gcloud'],'AWS':['aws','amazon web services'],'GitHub':['github','gh '],'Git':['git '],'PyTorch':['pytorch','torch'],'Hugging Face':['hugging face','huggingface'],'OAuth':['oauth'],'WebSocket':['websocket'],'OpenAI API':['openai api','api.openai.com'],'Anthropic API':['anthropic api','api.anthropic.com']})
def extract(records):
    found={}
    for text,source in records:
        lowered=(text or '').casefold()
        for name,(kind,pattern) in COMPILED.items():
            if name in found: continue
            if not any(trigger in lowered for trigger in TRIGGERS[name]): continue
            match=pattern.search(text or '')
            if match:
                found[name]={'name':name,'technology_type':kind,'evidence':{'kind':'literal_mention_or_command','inferred':False,'source':source,'excerpt':text[max(0,match.start()-35):match.end()+65]}}
    return list(found.values())

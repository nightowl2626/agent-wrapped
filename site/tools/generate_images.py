"""OpenRouter image generator for the Wrapped art pack (tools/asset_manifest.json -> public/assets/gen/).

The kit ships a complete default pack, so you only need this to restyle or add art.

    python tools/generate_images.py --dry-run                      # what would be generated + cost estimate
    python tools/generate_images.py --phase concept                # character sheets + first backgrounds
    python tools/generate_images.py --phase batch                  # everything else
    python tools/generate_images.py --only relay --force           # regenerate one asset
    python tools/generate_images.py --phase all --budget 2         # override the budget (USD)

* Uses the dedicated Image API (POST https://openrouter.ai/api/v1/images).
* Reads OPENROUTER_API_KEY from the environment or the nearest .env (site/, then the kit root). The key is never
  printed, logged or written anywhere.
* Cache: an asset is skipped when its output exists and its request hash (model, prompt, params, reference hashes)
  is unchanged. Metadata (model, prompt, params, reference hashes, file, cost) goes to public/assets/gen/generation_log.json.
* Budget: --budget (USD) caps the cumulative spend recorded in the log (only your own generations count; the
  default pack is free). Default: "image_budget_usd" from wrapped.config.json (5.0 if unset). A request is not sent
  if its estimate would exceed the remaining budget.
* Prompts must stay abstract: never put names, project names, quotes or anything from your history in them.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
KIT = SITE.parent
MANIFEST = SITE / "tools" / "asset_manifest.json"
OUT = SITE / "public" / "assets" / "gen"
LOG = OUT / "generation_log.json"
API = "https://openrouter.ai/api/v1/images"
ESTIMATE = {"openai/gpt-image-2.6-sunburst": 0.07, "bytedance-seed/seedream-5-5": 0.02}
REF_COST = {"bytedance-seed/seedream-5-5": 0.008}


def api_key() -> str:
    if os.environ.get("OPENROUTER_API_KEY"):
        return os.environ["OPENROUTER_API_KEY"]
    for d in (SITE, KIT):
        f = d / ".env"
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("OPENROUTER_API_KEY"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("OPENROUTER_API_KEY not found (environment or .env)")


def default_budget() -> float:
    try:
        sys.path.insert(0, str(KIT))
        from kitlib.config import load_config
        return float(load_config().raw.get("image_budget_usd") or 5.0)
    except (Exception, SystemExit):
        return 5.0


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_log():
    log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else {}
    log.setdefault("spent_usd", 0.0); log.setdefault("assets", {})
    return log


def build_prompt(asset, man):
    p = asset["prompt"].replace("{style_scene}", man.get("style_scene", man["style_core"])).replace("{style}", man["style_core"])
    for k, v in man["characters"].items():
        p = p.replace("{" + k + "}", v)
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["concept", "batch", "all"], default="concept")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--budget", type=float, default=None, help="USD cap (default: image_budget_usd from config)")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.budget is None:
        a.budget = default_budget()
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    log = load_log()
    todo = [x for x in man["assets"] if (a.only and x["id"] in a.only) or (not a.only and (a.phase == "all" or x["phase"] == a.phase))]
    key = None if a.dry_run else api_key()
    total_est = 0.0
    for asset in todo:
        cfg = man["models"]["character" if asset["kind"] in ("character", "pose", "scene_characters") else "scene"]
        model = asset.get("model", cfg["model"])
        params = dict(cfg["params"], aspect_ratio=asset["aspect_ratio"], background=asset["background"])
        prompt = build_prompt(asset, man)
        refs, ref_hashes = [], []
        for r in asset.get("refs", []):
            rp = OUT / f"{r}.png"
            if not rp.exists():
                print(f"skip {asset['id']}: reference {r} not generated yet"); break
            b = rp.read_bytes()
            ref_hashes.append(sha(b))
            refs.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(b).decode()}})
        else:
            req_hash = sha(json.dumps([model, prompt, params, ref_hashes], sort_keys=True).encode())
            out = OUT / f"{asset['id']}.png"
            prev = log["assets"].get(asset["id"])
            if out.exists() and prev and prev.get("request_hash") == req_hash and not a.force:
                print(f"cached {asset['id']}"); continue
            est = ESTIMATE.get(model, 0.08) + REF_COST.get(model, 0) * len(refs)
            total_est += est
            if a.dry_run:
                print(f"would generate {asset['id']} with {model} (~${est:.3f})"); continue
            if log["spent_usd"] + est > a.budget:
                print(f"budget stop before {asset['id']}: spent ${log['spent_usd']:.3f}, est ${est:.3f}, budget ${a.budget}"); break
            body = dict(model=model, prompt=prompt, **params)
            if refs:
                body["input_references"] = refs
            t0 = time.time()
            reqst = urllib.request.Request(API, data=json.dumps(body).encode(), method="POST",
                                           headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                                    "X-Title": "agent-wrapped-kit"})
            try:
                with urllib.request.urlopen(reqst, timeout=300) as resp:
                    data = json.loads(resp.read())
            except urllib.error.HTTPError as e:
                msg = e.read().decode("utf-8", "replace")[:400]
                print(f"error {asset['id']}: HTTP {e.code} {msg}"); continue
            item = data["data"][0]
            img = base64.b64decode(item["b64_json"]) if item.get("b64_json") else urllib.request.urlopen(item["url"], timeout=120).read()
            out.write_bytes(img)
            cost = (data.get("usage") or {}).get("cost")
            log["spent_usd"] = round(log["spent_usd"] + (cost if isinstance(cost, (int, float)) else est), 4)
            log["assets"][asset["id"]] = dict(default_pack=False, file=f"assets/gen/{out.name}", model=model, prompt=prompt, params=params,
                                              reference_ids=asset.get("refs", []), reference_sha256=ref_hashes, request_hash=req_hash,
                                              image_sha256=sha(img), cost_usd=cost, cost_estimated=cost is None, usage=data.get("usage"),
                                              seconds=round(time.time() - t0, 1), generated_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
            LOG.write_text(json.dumps(log, indent=1), encoding="utf-8")
            print(f"generated {asset['id']} cost={cost} total_spent=${log['spent_usd']:.3f}")
    if a.dry_run:
        print(f"estimated total ${total_est:.2f} (budget ${a.budget:.2f}, already spent ${log['spent_usd']:.2f})")


if __name__ == "__main__":
    main()

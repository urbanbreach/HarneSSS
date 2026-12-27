#!/usr/bin/env python3
"""Code Mode model catalog/classifier/image helper checks with a fake tool runtime."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODEMODE = Path(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "harness-codemode")).resolve()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-codemode-models-") as temporary:
        ws = Path(temporary)
        runtime = ws / "fake-runtime"
        runtime.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            "if args[:2] == ['tool', '--models']:\n"
            "    op = args[2]\n"
            "    if op == 'list':\n"
            "        mtype = args[3]\n"
            "        rows = {\n"
            "            'classifier': [{'provider':'test','id':'clf-1','name':'Classifier One','type':'classifier','contextWindow':8192,'maxTokens':512}],\n"
            "            'image': [{'provider':'test','id':'img-1','name':'Image One','type':'image','contextWindow':4096,'maxTokens':256}],\n"
            "            'chat': [{'provider':'test','id':'chat-1','name':'Chat One','type':'chat','contextWindow':32768,'maxTokens':2048}],\n"
            "        }[mtype]\n"
            "        print(json.dumps(rows))\n"
            "        raise SystemExit(0)\n"
            "    provider, model, request = args[3], args[4], json.loads(args[5])\n"
            "    usage = {'input':10,'output':5,'cache_read':0,'cache_write':0,'reasoning':0}\n"
            "    if op == 'decide':\n"
            "        kind = request.get('kind')\n"
            "        result = {'kind':kind,'choice':'','boolean':False,'score':0.0,'probability':0.8,'probabilities':[],'usage':usage,'cost_micros':120000}\n"
            "        if kind == 'choice':\n"
            "            choices = request.get('choices') or []\n"
            "            pick = choices[0] if choices else 'yes'\n"
            "            result['choice'] = pick\n"
            "            result['probability'] = 0.9\n"
            "            result['probabilities'] = [{'choice': c, 'probability': 0.9 if c == pick else 0.1} for c in choices]\n"
            "        elif kind == 'bool':\n"
            "            result['boolean'] = True\n"
            "            result['probability'] = 0.75\n"
            "        elif kind == 'score':\n"
            "            result['score'] = 2.0\n"
            "            result['probability'] = 0.6\n"
            "        print(json.dumps(result))\n"
            "        raise SystemExit(0)\n"
            "    if op == 'image':\n"
            "        print(json.dumps({'images':[{'type':'image','data':'iVBORw0KGgo=','mimeType':'image/png'}],'revised_prompt':'revised','usage':usage,'cost_micros':250000}))\n"
            "        raise SystemExit(0)\n"
            "raise SystemExit(2)\n"
        )
        runtime.chmod(0o755)
        env = os.environ.copy()
        env["PWD"] = str(ws)
        script = """
const list = models.getModelsOfType('classifier');
const available = models.getAvailableOfType('image', 'test');
const one = models.getModelOfType('image', 'test', 'img-1');
const missing = models.getModelOfType('image', 'test', 'missing');
const generated = models.generateImages({provider:'test', id:'img-1'}, {input:[{type:'text', text:'a cat'}]}, {size:'1K', aspectRatio:'16:9', outputFormat:'png'});
const classified = models.classify({provider:'test', id:'clf-1'}, {
  questions: {
    pick: {type:'choice', instructions:'choose', criteria:{yes:'yes', no:'no'}},
    ok: {type:'bool', instructions:'is it'},
    rate: {type:'score', instructions:'rate', criteria:['low','mid','high']}
  },
  state: {x: 1},
  images: []
});
return {
  list: list, available: available, one: one, missing: missing === undefined,
  generated: generated, classified: classified
};
"""
        proc = subprocess.run(
            [str(CODEMODE), "--workspace", str(ws), "--code", script, "--runtime", str(runtime), "--json"],
            env=env, capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        payload = json.loads(proc.stdout)
        value = payload["value"]
        assert [m["id"] for m in value["list"]] == ["clf-1"]
        assert [m["id"] for m in value["available"]] == ["img-1"]
        assert value["one"]["id"] == "img-1" and value["missing"] is True
        gen = value["generated"]
        assert gen["provider"] == "test" and gen["model"] == "img-1" and gen["stopReason"] == "stop", gen
        assert gen["output"] == [{"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"}], gen
        assert gen["usage"]["input"] == 10.0 and gen["usage"]["output"] == 5.0 and gen["usage"]["totalTokens"] == 15.0, gen
        assert abs(gen["usage"]["cost"]["total"] - 0.25) < 1e-9, gen
        cls = value["classified"]
        assert cls["provider"] == "test" and cls["model"] == "clf-1" and cls["stopReason"] == "stop", cls
        answers = cls["answers"]
        assert answers["pick"]["type"] == "choice" and answers["pick"]["choice"] == "yes", answers
        assert abs(answers["pick"]["probabilities"]["yes"] - 0.9) < 1e-9, answers
        assert abs(answers["pick"]["confidence"] - 0.9) < 1e-9, answers
        assert answers["ok"]["type"] == "bool" and abs(answers["ok"]["probability"] - 0.75) < 1e-9, answers
        assert answers["rate"]["type"] == "score" and answers["rate"]["score"] == 2.0, answers
        assert abs(answers["rate"]["confidence"] - 0.6) < 1e-9, answers
        assert abs(cls["usage"]["cost"]["total"] - 0.12) < 1e-9, cls
    print("ok: codemode model helper checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Official Cosmos-Transfer2.5 depth inference with a reproducible input manifest."""
import argparse
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--run',type=Path,required=True)
    p.add_argument('--checkpoint',type=Path,required=True)
    p.add_argument('--wait-for-render',type=float,default=0)
    args=p.parse_args();args.run=args.run.resolve()
    args.run.mkdir(parents=True,exist_ok=True)
    from cosmos_oss.init import init_environment,init_output_dir,cleanup_environment
    from cosmos_transfer2.config import SetupArguments,InferenceArguments
    from cosmos_transfer2.inference import Control2WorldInference
    init_environment()
    out=args.run/'cosmos';init_output_dir(out)
    # easy_io selects the loader by filename suffix. HF snapshot symlinks must
    # keep their .pt names instead of resolving to extensionless cache blobs.
    checkpoint=args.checkpoint.absolute()
    if not checkpoint.is_file() or checkpoint.suffix!='.pt':
        raise ValueError('Expected an existing .pt checkpoint path (preserve the HF snapshot symlink).')
    setup=SetupArguments(model='depth',output_dir=out,checkpoint_path=str(checkpoint),
        offload_guardrail_models=True,disable_guardrails=False,keep_going=False)
    start=time.monotonic()
    status=dict(state='loading',model='Cosmos-Transfer2.5-2B/depth',
        checkpoint=str(checkpoint),checkpoint_blob=str(checkpoint.resolve()),guardrails_enabled=True,
        repo_revision=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        role='Newton-conditioned video generation; not an independent force or future-state predictor')
    def save(): (args.run/'cosmos-status.json').write_text(json.dumps(status,indent=2))
    save()
    try:
        inference=Control2WorldInference(setup,batch_hint_keys=['depth'])
        status.update(state='waiting_for_newton_render',load_seconds=time.monotonic()-start);save()
        deadline=time.monotonic()+args.wait_for_render
        path=args.run/'cosmos-transfer.json'
        while not path.exists() and time.monotonic()<deadline: time.sleep(2)
        if not path.exists(): raise FileNotFoundError(path)
        samples,keys=InferenceArguments.from_files([path])
        assert keys==['depth']
        status.update(state='generating',config_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            input_hashes={key:hashlib.sha256((args.run/key).read_bytes()).hexdigest()
                          for key in ['initial.png','newton.mp4','depth-control.mp4','newton.json']})
        save()
        videos=[Path(v) for v in inference.generate(samples,output_dir=out)]
        if not videos or not all(v.is_file() for v in videos):
            raise RuntimeError('Inference returned without a video artifact')
        status.update(state='generated',wall_seconds=time.monotonic()-start,
            videos=[str(v) for v in videos],physically_validated=False)
        save()
    except Exception as exc:
        status.update(state='failed',error=str(exc),wall_seconds=time.monotonic()-start);save()
        raise
    finally: cleanup_environment()


if __name__=='__main__':main()

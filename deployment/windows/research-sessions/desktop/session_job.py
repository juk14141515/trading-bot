import argparse
import json
from pathlib import Path

from gpu_research import MAX_INPUT_BYTES, run, validate
from research_session import PRESETS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--preset', choices=PRESETS, required=True)
    args = parser.parse_args()
    if args.input.stat().st_size > MAX_INPUT_BYTES or args.output.exists():
        raise ValueError('Input too large or output already exists')
    job = validate(json.loads(args.input.read_text(encoding='utf-8-sig')))
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA required; no CPU fallback')
    settings = PRESETS[args.preset]
    torch.set_num_threads(settings['threads'])
    torch.cuda.set_per_process_memory_fraction(settings['memory_fraction'], 0)
    result = run(job)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')


if __name__ == '__main__':
    main()

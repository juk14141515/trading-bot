"""Optional CUDA research workload; inputs and outputs remain reviewable files."""

import argparse
import hashlib
import json
import math
import random
import time
from datetime import datetime, timezone
from pathlib import Path

VERSION = 'gpu-block-bootstrap-v1'
MAX_INPUT_BYTES = 4_000_000


def validate(job):
    required = {'schema', 'kind', 'source', 'evidence', 'daily_returns', 'paths', 'horizon', 'block_days', 'seed'}
    if not isinstance(job, dict) or set(job) != required:
        raise ValueError('Unexpected research job fields')
    if job['schema'] != 1 or job['kind'] != 'gpu_block_bootstrap_v1':
        raise ValueError('Unsupported research workload')
    if job['evidence'] not in ('synthetic', 'historical_proxy', 'reconciled_paper'):
        raise ValueError('Explicit evidence class required')
    if not isinstance(job['source'], str) or not 1 <= len(job['source']) <= 1000:
        raise ValueError('Dataset source required')
    for key, minimum, maximum in [('paths', 16, 1048576), ('horizon', 5, 504),
                                  ('block_days', 1, 60), ('seed', 0, 2147483647)]:
        if type(job[key]) is not int or not minimum <= job[key] <= maximum:
            raise ValueError('Invalid ' + key)
    values = job['daily_returns']
    if not isinstance(values, list) or not 60 <= len(values) <= 100000:
        raise ValueError('Supply 60 to 100000 daily fractional returns')
    for value in values:
        if type(value) not in (int, float) or not math.isfinite(value) or not -1 <= value <= 1:
            raise ValueError('Daily returns must be finite fractions from -1 to 1')
    return job


def index_batches(job, batch_size=2048):
    generator = random.Random(job['seed'])
    for start in range(0, job['paths'], batch_size):
        rows = []
        for path_index in range(min(batch_size, job['paths'] - start)):
            indices = []
            while len(indices) < job['horizon']:
                block_start = generator.randrange(len(job['daily_returns']) - job['block_days'] + 1)
                indices.extend(range(block_start, block_start + job['block_days']))
            rows.append(indices[:job['horizon']])
        yield rows


def reference(job, indices):
    output = []
    for row in indices:
        wealth, peak, drawdown = 1.0, 1.0, 0.0
        for index in row:
            wealth *= 1 + job['daily_returns'][index]
            peak = max(peak, wealth)
            drawdown = max(drawdown, 1 - wealth / peak)
        output.append((wealth - 1, drawdown))
    return output


def gpu_batch(torch, values, indices):
    selected = values[torch.tensor(indices, dtype=torch.int64, device='cuda:0')]
    wealth = torch.cumprod(1 + selected, dim=1)
    peak = torch.cummax(torch.cat((torch.ones((len(indices), 1), dtype=torch.float64, device='cuda:0'), wealth), dim=1), dim=1).values[:, 1:]
    drawdown = torch.amax(1 - wealth / peak, dim=1)
    return torch.stack((wealth[:, -1] - 1, drawdown), dim=1)


def run(job, cancel=lambda: False):
    validate(job)
    try:
        import torch
    except ImportError as problem:
        raise RuntimeError('CUDA-enabled PyTorch is not installed in this Python environment') from problem
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA is unavailable; GPU research cannot start')
    torch.cuda.set_device(0)
    torch.cuda.reset_peak_memory_stats(0)
    started = time.monotonic()
    results = []
    with torch.inference_mode():
        values = torch.tensor(job['daily_returns'], dtype=torch.float64, device='cuda:0')
        for batch_number, indices in enumerate(index_batches(job)):
            if cancel():
                raise RuntimeError('GPU research cancelled between batches')
            if time.monotonic() - started > 60:
                raise TimeoutError('GPU workload exceeded its 60-second batch budget')
            output = gpu_batch(torch, values, indices)
            torch.cuda.synchronize(0)
            if not bool(torch.isfinite(output).all().item()):
                raise ValueError('Nonfinite simulation output')
            if batch_number == 0:
                expected = reference(job, indices[:16])
                actual = output[:16].cpu().tolist()
                if any(not math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-10)
                       for actual_row, expected_row in zip(actual, expected)
                       for left, right in zip(actual_row, expected_row)):
                    raise ValueError('CPU/GPU parity check failed')
            results.extend(output.cpu().tolist())
        torch.cuda.synchronize(0)
    ending = sorted(row[0] for row in results)
    losses = sorted(row[1] for row in results)
    return {'version': VERSION, 'status': 'review_required', 'evidence': job['evidence'],
            'source': job['source'], 'input_sha256': hashlib.sha256(json.dumps(job, sort_keys=True, allow_nan=False).encode()).hexdigest(),
            'completed_at': datetime.now(timezone.utc).isoformat(), 'device': torch.cuda.get_device_name(0),
            'backend': 'cuda:0', 'torch_version': str(torch.__version__), 'cuda_version': str(torch.version.cuda),
            'paths_completed': len(results), 'horizon_sessions': job['horizon'],
            'elapsed_seconds': time.monotonic() - started,
            'peak_allocated_bytes': torch.cuda.max_memory_allocated(0), 'cpu_parity_paths': 16,
            'ending_return_p05': ending[int(.05 * (len(ending) - 1))],
            'ending_return_p50': ending[int(.5 * (len(ending) - 1))],
            'maximum_drawdown_p95': losses[int(.95 * (len(losses) - 1))],
            'losing_path_fraction': sum(value < 0 for value in ending) / len(ending),
            'limitations': 'Resamples contiguous daily return blocks. Assumes supplied returns already reflect costs and capital constraints. Does not model new regimes, execution, intraday stops or future profitability. Evidence label is supplied, not independently verified.'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.input.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError('Input exceeds size limit')
    job = json.loads(args.input.read_text(encoding='utf-8-sig'))
    result = run(job)
    if args.output.exists():
        raise ValueError('Choose a new output filename; existing result preserved')
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps({key: result[key] for key in ('status', 'device', 'backend', 'paths_completed', 'elapsed_seconds', 'peak_allocated_bytes', 'cpu_parity_paths')}))


if __name__ == '__main__':
    main()

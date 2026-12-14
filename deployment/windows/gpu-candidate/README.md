# Ponder GPU research candidate

Prepared from the current server research-control code. NOT installed or activated.
The desktop is unavailable. Its most recent server report is stale and says stopped;
it detected an RTX 3070 and reported 15 studies requiring review. No queue or review
database is changed by this package.

## What is ready

- `candidate/gpu_research.py`: real CUDA calculations for bounded block-bootstrap risk studies.
  Samples contiguous daily-return blocks, computes compounded returns and drawdowns,
  and checks 16 identical paths against an independent standard-library CPU calculation.
  Records GPU name, CUDA backend, completed paths, synchronized duration and peak tensor memory.
- `candidate/remote_protocol.py`: existing restricted SSH control protocol extended with
  `gpu_enable` and `gpu_disable`. Old workers cannot receive GPU commands. The desktop
  must explicitly report support and CUDA availability first. Commands retain expiry,
  online, pending-command and acknowledgement checks.
- `candidate/research_pc.html`: capability-gated GPU controls in the existing dashboard,
  with pending requests and last-reported execution evidence. Existing authenticated
  route and CSRF checks remain in `remote_views.py`.
- `baseline/` and `server-baseline.json`: preserved current server implementation and hashes.

## Desktop test, when available

Extract this package separately from the current worker. In PowerShell, enter the
`candidate` folder and run `./Run-Gpu-Test.ps1 -Python 'PATH-TO-THE-CUDA-PYTHON.exe'`.
Use the same Python environment that passed the desktop CUDA test. This script
does not install packages or change the current worker. The synthetic study is a
mechanics test with 262144 paths and a 252-session horizon, not market evidence.
The workload uses bounded batches; it need not keep utilization high after completion.
If PowerShell blocks scripts, run the equivalent directly:

    python gpu_research.py --input synthetic-gpu-job.json --output gpu-test-result.json

Inspect `backend=cuda:0`, positive `peak_allocated_bytes`, completed paths and
`cpu_parity_paths=16`. No claim of desktop CUDA execution is made before this test.

## Remaining integration

The latest desktop supervisor and remote client source are not in this laptop's
workspace. The older local worker is version 1.0; the desktop reported engine 1.1.
Do not overwrite the desktop worker with the older local package.

Use `Collect-Desktop-Source.ps1` from this package on the desktop, supplying its
worker folder, to collect code and documentation without configuration, identities,
queue databases or results. Review the collected sources before sharing them.

Adapt that current supervisor to persist a GPU permission flag, recognize the two
GPU actions, launch only the fixed GPU module as a bounded subprocess, keep SSH
heartbeats responsive, and report `hardware.gpu_research` with:

    {"protocol":1,"controls_supported":true,"cuda_available":true,
     "enabled":false,"state":"idle","last_result":{}}

Advertise support only after handlers work. Disable must stop between batches and
preserve job/review state. Add the chosen study to its allowlisted queue contract.
The existing CPU replay stays on CPU; this candidate provides a separate GPU study.

Before deploying, take a recoverable server snapshot, recheck `server-baseline.json`
hashes, back up each changed file, run protocol/auth tests, then activate desktop and
server pieces together. Verify Enable/Disable acknowledgement and CUDA study output
through outbound restricted SSH. No server files, SSH accounts or services were changed
while preparing this package. No deployment installer is included because the current
desktop supervisor integration is still required.

## Interpretation

GPU availability is permission/capability, not evidence of current computation.
GPU memory allocation and synchronized completion demonstrate that this workload
ran on CUDA; utilization percentages require separately sampled device telemetry.
Results remain review-required. Input return provenance and costs must be reviewed.
Block sampling does not forecast unseen regimes or validate the trading strategy.

API references: https://docs.pytorch.org/docs/stable/cuda and
https://pytorch.org/get-started/locally/.

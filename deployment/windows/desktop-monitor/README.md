# Ponder desktop hardware monitor and GPU research

1. Extract this download into a separate folder on your research PC.
2. Keep your current research panel running for existing CPU controls and reviews.
3. In PowerShell in the extracted folder run:

       ./Start-Desktop-Monitor.ps1 -WorkerFolder 'D:\ddd\PonderResearchWorker-Windows-v1' -Python 'python'

   Use the Python executable/environment that passed your desktop CUDA test. If
   script execution is blocked, run directly in a terminal you leave open:

       python pc_monitor.py --config 'D:\ddd\PonderResearchWorker-Windows-v1\config.json'

4. Open https://dashboard.ponderinvestai.com/research/pc and sign in. A new sample
   should arrive about every ten seconds. Click **Run GPU verification** to execute
   the bundled synthetic study on CUDA, then inspect the completed-path count,
   CPU comparison and peak GPU memory. A passed old CUDA test alone does not prove
   this new study ran. Downloading this package does not start anything.

The launcher checks the restricted SSH connection before starting a hidden monitor.
It reads the existing config's remote host, ponder-worker user, identity_file and
known_hosts_file. Those fields must already be configured from your working SSH
integration. It never accepts the ubuntu administrator account or changes config.
It uses strict host checking, a fixed forced-command protocol and no forwarding.
Private keys stay on the PC. If your supervisor uses another config file, run
pc_monitor.py directly with --config pointing to that file with the same remote schema.

The agent sends GPU temperature, utilization, VRAM, power, limit and fan readings
when nvidia-smi supports them. Windows CPU/RAM readings and top memory processes
are included. Missing sensors remain unavailable. CPU temperature needs an additional
supported sensor provider and is not guessed. Process names/PIDs, cumulative CPU
seconds and memory are sent; command lines, executable paths and environment are not.
Windows WDDM can omit GPU process memory and noncompute graphics processes.

**GPU research:** The bundled verification resamples 262144 synthetic paths with
252 daily steps, computes returns/drawdowns and checks 16 paths against independent
CPU arithmetic. It is a mechanics test. Meaningful studies require reviewed input
daily returns (already adjusted for costs and portfolio constraints). Put validated
job JSON files in gpu_jobs beside pc_monitor.py and select **Run queued GPU studies**.
The bundled JSON documents the exact schema. Results remain review-required.

Only this agent's GPU child is controlled. Stop GPU studies interrupts its current
child and preserves the input as .interrupted. Completed/failed inputs are retained
with corresponding suffixes. Results/logs stay in monitor_runtime. Work is bounded
to one child and a 90-second parent limit; each workload also checks a 60-second
budget between batches. No performance-speedup or continuous high-utilization
guarantee is claimed. Idle GPU usage after a completed job is expected.

Use Windows Task Manager to end the specific pc_monitor.py process if you need to
stop monitoring; other Python processes may be your existing worker. No login
startup task, inbound PC port, power setting, driver or package installation is made.
Keep the PC awake and monitor running when away. The server retains up to 24 hours
of bounded telemetry, including process names; only dashboard-authenticated users
can view it. These samples are not a continuous hardware-protection service.

Current delivery: server dashboard and restricted monitor protocol installed;
desktop installation and actual CUDA verification still need to be performed on the PC.

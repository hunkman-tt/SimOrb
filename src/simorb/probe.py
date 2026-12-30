"""Single read-only Linux program for local pipes and the SSH stdin channel.

The parser is packaged alongside this module. Never interpolate user config,
paths, credentials or network input into executable source.
"""
from pathlib import Path

_PARSER = Path(__file__).with_name("spectre_parser.py").read_text(encoding="utf-8")

REMOTE_PROBE_PY = _PARSER.partition("# Client compatibility API")[0] + r"""
import json, os, signal, socket, stat, sys, time
from contextlib import contextmanager

HZ = float(os.sysconf('SC_CLK_TCK'))
PAGE_MB = float(os.sysconf('SC_PAGE_SIZE')) / (1024.0 * 1024.0)
MY_UID = os.getuid()
MY_PID = os.getpid()
ENABLE_EDA = os.environ.get('SIMORB_EDA_PLUGIN', '1') != '0'
IGNORED_IDLE_COMMS = {
    'sshd', 'bash', 'sh', 'zsh', 'csh', 'tcsh', 'fish', 'tmux', 'screen',
    'dbus-daemon', 'systemd', 'sd-pam', 'sftp-server', 'sleep',
}

@contextmanager
def owned_proc(pid):
    path = '/proc/{}'.format(pid)
    if os.stat(path, follow_symlinks=False).st_uid != MY_UID:
        raise PermissionError()
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if os.fstat(fd).st_uid != MY_UID:
            raise PermissionError()
        yield fd
    finally:
        os.close(fd)


def proc_text(fd, name):
    handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
    with os.fdopen(handle, 'r', errors='replace') as stream:
        if os.fstat(handle).st_uid != MY_UID or os.fstat(fd).st_uid != MY_UID:
            raise PermissionError()
        return stream.read(8192)


def checked_stat(fd):
    status = proc_text(fd, 'status')
    ids = next(line.split()[1:] for line in status.splitlines() if line.startswith('Uid:'))
    if len(ids) != 4 or any(int(uid) != MY_UID for uid in ids):
        raise PermissionError()
    return proc_text(fd, 'stat')


def discover_spectre_log(pid, starttime):
    # Keep all process lookups relative to the same /proc directory.
    try:
        with owned_proc(pid) as fd:
            def verify():
                if int(checked_stat(fd).rsplit(')', 1)[1].split()[19]) != starttime:
                    raise PermissionError()
            verify()
            cwd = os.readlink('cwd', dir_fd=fd)
            paths = []
            handles = os.open('fd', os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                if os.fstat(handles).st_uid != MY_UID:
                    raise PermissionError()
                # Directory-fd scandir arrived in 3.7. On 3.6 use a bounded
                # cwd fallback, never follow an unverified process path.
                if os.scandir in os.supports_fd:
                    with os.scandir(handles) as entries:
                        for index, entry in enumerate(entries):
                            if index >= 512:
                                break
                            try:
                                target = os.readlink(entry.name, dir_fd=handles)
                            except OSError:
                                continue
                            base = os.path.basename(target).lower()
                            if base in ('spectre.out', 'job.log') or ('spectre' in base and base.endswith('.log')):
                                paths.append(target)
            finally:
                os.close(handles)
            verify()
            for rel in ('psf/spectre.out', 'spectre.out', '../psf/spectre.out'):
                paths.append(os.path.normpath(os.path.join(cwd, rel)))
            for path in paths:
                if not path.startswith('/'):
                    continue
                try:
                    st = os.lstat(path)
                    if st.st_uid == MY_UID and stat.S_ISREG(st.st_mode):
                        return path, cwd
                except OSError:
                    continue
            return '', cwd
    except (OSError, ValueError, IndexError, StopIteration):
        return '', ''


def parse_spectre_tail(log_path, state):
    if not log_path:
        return None
    try:
        handle = os.open(log_path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY)
        with os.fdopen(handle, 'rb') as f:
            st = os.fstat(handle)
            if st.st_uid != MY_UID or not stat.S_ISREG(st.st_mode):
                return None
            stamp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            previous = state.get('stamp')
            if previous == stamp:
                return state['parsed']
            if previous and (previous[:2] != stamp[:2] or st.st_size < previous[2]):
                state['estimator'] = HybridETAEstimator()
            sz = st.st_size
            if sz > 10240:
                f.seek(sz - 10240)
            chunk = f.read(10240).decode('utf-8', 'replace')
    except Exception:
        return None

    # Only cache derived fields. Never keep log contents or skip the ownership check.
    state['parsed'] = parse_spectre_tail_text(chunk, st.st_mtime)
    state['stamp'] = stamp
    return state['parsed']


def get_static_info():
    logical = os.cpu_count() or 1
    model = ''
    pairs = set()
    phys_id = None
    core_id = None
    try:
        with open('/proc/cpuinfo', 'r') as f:
            for line in f:
                if line.startswith('model name') and not model:
                    parts = line.split(':', 1)
                    if len(parts) == 2:
                        model = parts[1].strip()
                elif line.startswith('physical id'):
                    phys_id = line.split(':', 1)[1].strip()
                elif line.startswith('core id'):
                    core_id = line.split(':', 1)[1].strip()
                elif not line.strip():
                    if phys_id is not None and core_id is not None:
                        pairs.add((phys_id, core_id))
                    phys_id = None
                    core_id = None
            if phys_id is not None and core_id is not None:
                pairs.add((phys_id, core_id))
    except Exception:
        pass
    physical = len(pairs) if pairs else max(1, logical // 2)
    short_model = model.replace('Intel(R) ', '').replace('(R)', '').replace('(TM)', '').replace(' CPU', '')
    short_model = ' '.join(short_model.split())
    return {
        'hostname': socket.gethostname(),
        'logical_cpus': logical,
        'physical_cores': physical,
        'cpu_model': short_model,
        'uid': MY_UID,
    }


def read_cpu_stat():
    with open('/proc/stat', 'r') as f:
        line = f.readline()
    parts = line.split()
    vals = [int(x) for x in parts[1:9]]
    while len(vals) < 8:
        vals.append(0)
    idle_all = vals[3] + vals[4]
    busy = vals[0] + vals[1] + vals[2] + vals[5] + vals[6] + vals[7]
    total = busy + idle_all
    return busy, total, vals[4]


def read_uptime():
    with open('/proc/uptime', 'r') as f:
        return float(f.readline().split()[0])


def read_loadavg():
    with open('/proc/loadavg', 'r') as f:
        parts = f.readline().split()
    run_tot = parts[3].split('/')
    return (
        float(parts[0]),
        float(parts[1]),
        float(parts[2]),
        int(run_tot[0]),
        int(run_tot[1]),
    )


def read_meminfo():
    total_kb = 0
    avail_kb = 0
    free_kb = 0
    buf_kb = 0
    cache_kb = 0
    with open('/proc/meminfo', 'r') as f:
        for line in f:
            if line.startswith('MemTotal:'):
                total_kb = int(line.split()[1])
            elif line.startswith('MemAvailable:'):
                avail_kb = int(line.split()[1])
            elif line.startswith('MemFree:'):
                free_kb = int(line.split()[1])
            elif line.startswith('Buffers:'):
                buf_kb = int(line.split()[1])
            elif line.startswith('Cached:'):
                cache_kb = int(line.split()[1])
    if avail_kb <= 0:
        avail_kb = free_kb + buf_kb + cache_kb
    used_kb = max(0, total_kb - avail_kb)
    pct = (100.0 * used_kb / total_kb) if total_kb > 0 else 0.0
    return (
        total_kb / (1024.0 * 1024.0),
        used_kb / (1024.0 * 1024.0),
        avail_kb / (1024.0 * 1024.0),
        pct,
    )


def read_my_procs():
    # STRICTLY inspect ONLY processes owned by MY_UID (current authenticated SSH user).
    procs = {}
    try:
        entries = os.listdir('/proc')
    except Exception:
        return procs
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == MY_PID:
            continue
        try:
            with owned_proc(pid) as fd:
                data = checked_stat(fd)
        except Exception:
            continue
        lpar = data.find('(')
        rpar = data.rfind(')')
        if lpar < 0 or rpar < 0:
            continue
        comm = data[lpar + 1:rpar]
        rest = data[rpar + 2:].split()
        if len(rest) < 22:
            continue
        try:
            utime = int(rest[11])
            stime = int(rest[12])
            nlwp = int(rest[17])
            starttime = int(rest[19])
            rss_pages = int(rest[21])
        except Exception:
            continue
        procs[pid] = (comm, utime + stime, nlwp, starttime, rss_pages * PAGE_MB)
    return procs


static_info = get_static_info()
logical_cpus = float(static_info['logical_cpus'])

prev_t = time.monotonic()
prev_busy, prev_total, prev_iow = read_cpu_stat()
prev_procs = read_my_procs()

job_cache = {}


def update_sim_job(pid, comm, starttime, pcores, nlwp, rss_mb, elapsed_s, now_mono):
    key = (pid, starttime)
    st = job_cache.get(key)
    if st is None:
        log_path, cwd = discover_spectre_log(pid, starttime)
        st = {
            'log_path': log_path,
            'cwd': cwd,
            'name': extract_job_name(log_path, cwd, comm),
            'estimator': HybridETAEstimator(),
            'retry_discover_t': now_mono,
        }
        job_cache[key] = st
    elif not st['log_path'] and (now_mono - st['retry_discover_t']) >= 4.0:
        st['retry_discover_t'] = now_mono
        lp, cwd = discover_spectre_log(pid, starttime)
        if lp:
            st['log_path'] = lp
            st['cwd'] = cwd
            st['name'] = extract_job_name(lp, cwd, comm)

    parsed = parse_spectre_tail(st['log_path'], st) if st['log_path'] else None
    if parsed is None:
        if st['log_path']:
            st['log_path'] = ''
            st['estimator'] = HybridETAEstimator()
            st.pop('stamp', None)
            st.pop('parsed', None)
        return {
            'kind': 'eda',
            'pid': pid,
            'comm': comm,
            'name': st['name'],
            'cores': round(pcores, 2),
            'nlwp': nlwp,
            'rss_mb': round(rss_mb, 1),
            'elapsed_s': round(elapsed_s, 1),
            'stage': 'unknown',
            'stage_detail': '运行中',
            'pct': None,
            'sim_time_str': '',
            'step_str': '',
            'slow_step': False,
            'eta_s': None,
        }

    stage = parsed['stage']
    stage_detail = parsed['stage_detail']
    pct = parsed['pct']
    sim_time_s = parsed['sim_time_s']
    t_stop_s = parsed['t_stop_s']
    step_s = parsed['step_s']

    sim_time_str = fmt_sim_pair(sim_time_s, t_stop_s) if sim_time_s is not None else ''
    step_str = fmt_si_time(step_s) if step_s is not None else ''
    eta_s = None
    slow_step = False

    if stage == 'done':
        st['estimator'] = HybridETAEstimator()
        eta_s = 0.0
    elif parsed.get('pct_approx'):
        # Compact marks can be minutes apart. Use the overall rate, since
        # a quiet 90 s window is normal and does not indicate a slow step.
        eta_s = parsed.get('eta_s')
        if eta_s is None and pct > 0 and elapsed_s > 0:
            eta_s = elapsed_s * (100.0 - pct) / pct
    elif pct is not None and stage in ('tran', 'tran_init'):
        # Keep the fallback rate and stall history warm even when Spectre supplies an ETA.
        result = st['estimator'].update(pct, elapsed_s, pcores, now_mono)
        stage, eta_s, slow_step = result.stage, result.eta_s, result.slow_step
        if parsed.get('eta_s') is not None:
            stage, eta_s = 'tran', parsed['eta_s']
    else:
        st['estimator'] = HybridETAEstimator()

    return {
        'kind': 'eda',
        'pid': pid,
        'comm': comm,
        'name': st['name'],
        'cores': round(pcores, 2),
        'nlwp': nlwp,
        'rss_mb': round(rss_mb, 1),
        'elapsed_s': round(elapsed_s, 1),
        'stage': stage,
        'stage_detail': stage_detail,
        'pct_approx': parsed.get('pct_approx', False),
        'pct': pct,
        'sim_time_str': sim_time_str,
        'step_str': step_str,
        'slow_step': slow_step,
        'eta_s': round(eta_s, 1) if eta_s is not None else None,
    }


time.sleep(0.25)


def sample_once():
    global prev_t, prev_busy, prev_total, prev_iow, prev_procs
    now_t = time.monotonic()
    dt = max(0.05, now_t - prev_t)
    busy, total, iow = read_cpu_stat()
    cur_procs = read_my_procs()
    up_sec = read_uptime()
    l1, l5, l15, prun, ptot = read_loadavg()
    mtot, mused, mavail, mpct = read_meminfo()

    d_total = max(1, total - prev_total)
    d_busy = max(0, busy - prev_busy)
    d_iow = max(0, iow - prev_iow)

    total_pct = min(100.0, 100.0 * d_busy / d_total)
    iow_pct = min(100.0, 100.0 * d_iow / d_total)
    total_cores = logical_cpus * (float(d_busy) / float(d_total))

    my_cores_raw = 0.0
    spectre_cnt = 0
    spectre_cores = 0.0
    virtuoso_cnt = 0
    virtuoso_cores = 0.0
    calibre_cnt = 0
    calibre_cores = 0.0
    sim_jobs = []
    other_eda = []
    general_procs = []
    alive_keys = set()

    for pid, (comm, cpu_jiffies, nlwp, starttime, rss_mb) in cur_procs.items():
        if pid in prev_procs and prev_procs[pid][3] == starttime:
            dj = max(0, cpu_jiffies - prev_procs[pid][1])
            pcores = float(dj) / (dt * HZ)
        else:
            age = max(0.05, up_sec - (float(starttime) / HZ))
            if age < dt * 1.5:
                pcores = min(float(nlwp), float(cpu_jiffies) / (dt * HZ))
            else:
                pcores = 0.0
        my_cores_raw += pcores
        elapsed_s = max(0.0, up_sec - (float(starttime) / HZ))

        clow = comm.lower()
        is_eda_item = False
        if ENABLE_EDA:
            if clow.startswith('spectre') or clow == 'aps':
                is_eda_item = True
                spectre_cnt += 1
                spectre_cores += pcores
                alive_keys.add((pid, starttime))
                sim_jobs.append(update_sim_job(pid, comm, starttime, pcores, nlwp, rss_mb, elapsed_s, now_t))
            elif clow.startswith('calibre'):
                is_eda_item = True
                calibre_cnt += 1
                calibre_cores += pcores
                other_eda.append({
                    'kind': 'eda',
                    'pid': pid, 'comm': comm, 'name': comm,
                    'cores': round(pcores, 2), 'nlwp': nlwp, 'rss_mb': round(rss_mb, 1),
                    'elapsed_s': round(elapsed_s, 1),
                    'stage': 'other', 'stage_detail': 'Calibre 签核',
                    'pct': None, 'sim_time_str': '', 'step_str': '',
                    'slow_step': False, 'eta_s': None,
                })
            elif clow.startswith('virtuoso'):
                virtuoso_cnt += 1
                virtuoso_cores += pcores

        if not is_eda_item:
            # Track active user processes for general fallback mode
            if (pcores >= 0.05) or (rss_mb >= 80.0 and clow not in IGNORED_IDLE_COMMS):
                general_procs.append({
                    'kind': 'process',
                    'pid': pid,
                    'comm': comm,
                    'name': comm,
                    'cores': round(pcores, 2),
                    'nlwp': nlwp,
                    'rss_mb': round(rss_mb, 1),
                    'elapsed_s': round(elapsed_s, 1),
                    'stage': 'process',
                    'stage_detail': comm,
                    'pct': None,
                    'sim_time_str': '',
                    'step_str': '',
                    'slow_step': False,
                    'eta_s': None,
                })

    for k in list(job_cache.keys()):
        if k not in alive_keys:
            del job_cache[k]

    sim_jobs.sort(key=lambda x: (x['cores'], x['eta_s'] if x['eta_s'] is not None else -1.0, -x['pid']), reverse=True)
    other_eda.sort(key=lambda x: (x['cores'], x['rss_mb']), reverse=True)
    general_procs.sort(key=lambda x: (x['cores'], x['rss_mb'], -x['pid']), reverse=True)

    all_eda = sim_jobs + other_eda
    if ENABLE_EDA and all_eda:
        jobs_mode = 'eda'
        active_items = all_eda
    elif general_procs:
        jobs_mode = 'process'
        active_items = general_procs
    else:
        jobs_mode = 'idle'
        active_items = []

    etas = [j['eta_s'] for j in sim_jobs if j['eta_s'] is not None]
    batch_eta_s = max(etas) if etas else None

    my_cores = min(my_cores_raw, total_cores)
    other_cores = max(0.0, total_cores - my_cores)
    idle_cores = max(0.0, logical_cpus - total_cores)

    prev_t = now_t
    prev_busy, prev_total, prev_iow = busy, total, iow
    prev_procs = cur_procs

    return {
        'ts': time.time(),
        'static': static_info,
        'total_pct': round(total_pct, 2),
        'iowait_pct': round(iow_pct, 2),
        'total_cores': round(total_cores, 2),
        'my_cores': round(my_cores, 2),
        'my_cores_raw': round(my_cores_raw, 2),
        'my_pct': round(100.0 * my_cores / logical_cpus, 2),
        'other_cores': round(other_cores, 2),
        'idle_cores': round(idle_cores, 2),
        'load': [round(l1, 2), round(l5, 2), round(l15, 2)],
        'procs_run': prun,
        'procs_tot': ptot,
        'mem_total_gb': round(mtot, 1),
        'mem_used_gb': round(mused, 1),
        'mem_avail_gb': round(mavail, 1),
        'mem_pct': round(mpct, 2),
        'jobs_mode': jobs_mode,
        'eda': {
            'spectre_cnt': spectre_cnt,
            'spectre_cores': round(spectre_cores, 2),
            'virtuoso_cnt': virtuoso_cnt,
            'virtuoso_cores': round(virtuoso_cores, 2),
            'calibre_cnt': calibre_cnt,
            'calibre_cores': round(calibre_cores, 2),
            'batch_eta_s': round(batch_eta_s, 1) if batch_eta_s is not None else None,
            'total_sim_jobs': len(active_items),
        },
        'sim_jobs': active_items[:MAX_SIM_JOBS],
    }


sys.stdout.write(json.dumps(sample_once()) + '\n')
sys.stdout.flush()

def expire(_signum, _frame):
    raise SystemExit(0)


signal.signal(signal.SIGALRM, expire)
while True:
    # TextIO can buffer a second tick, so polling the underlying fd is unsafe.
    signal.alarm(25)
    line = sys.stdin.readline(16)
    if not line:
        break
    if line.strip() == 'q':
        break
    signal.alarm(25)
    if line.strip() == 'ping':
        continue
    sys.stdout.write(json.dumps(sample_once()) + '\n')
    sys.stdout.flush()
"""


def run_local_worker():
    import os
    import signal
    import sys

    if sys.platform != "linux" or os.geteuid() == 0 or sys.stdin.isatty():
        return 2
    signal.alarm(25)
    os.environ["SIMORB_EDA_PLUGIN"] = "1"
    exec(REMOTE_PROBE_PY, {})
    return 0


if __name__ == "__main__":
    raise SystemExit(run_local_worker())

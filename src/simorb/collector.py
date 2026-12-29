"""Persistent read-only SSH collector for Linux server telemetry + EDA / general job tracking.

Safety & compliance:
- Strictly read-only: reads /proc/stat, /proc/loadavg, /proc/meminfo, /proc/cpuinfo,
  and /proc/<pid>/* plus tail(<=10KB) of spectre.out ONLY for processes owned by the
  authenticated SSH user (os.getuid()).
- Never inspects, opens, or interacts with any other user's processes.
- Remote probe automatically exits on stdin EOF or idle timeout (25s), preventing orphans.
- Supports SSH keys (including passphrase-protected keys), ~/.ssh/config, SSH Agent,
  and runtime memory-only passwords without writing credentials to disk.
"""

from __future__ import annotations

import base64
import math
import re
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import paramiko

from simorb.config import AppConfig, RuntimeCredentials, ServerProfile

# Python 3.6+ compatible remote read-only probe script.
# Runs over a single persistent SSH channel and emits 1 compact JSON line per stdin tick.
REMOTE_PROBE_PY = r"""
import collections, json, os, re, signal, socket, stat, sys, time
from contextlib import contextmanager

HZ = float(os.sysconf('SC_CLK_TCK'))
PAGE_MB = float(os.sysconf('SC_PAGE_SIZE')) / (1024.0 * 1024.0)
MY_UID = os.getuid()
MY_PID = os.getpid()
ENABLE_EDA = os.environ.get('SIMORB_EDA_PLUGIN', '1') != '0'

SI_SCALE = {
    '': 1.0,
    'm': 1e-3,
    'u': 1e-6,
    'n': 1e-9,
    'p': 1e-12,
    'f': 1e-15,
    'a': 1e-18,
    'k': 1e3,
    'K': 1e3,
    'M': 1e6,
    'G': 1e9,
}

RE_TRAN = re.compile(
    r'tran:\s*time\s*=\s*([0-9.eE+-]+)\s*([a-zA-Z]*s)\s*'
    r'\(\s*([0-9.eE+-]+)\s*([a-zA-Z]?)\s*%\s*\)'
    r'(?:,\s*step\s*=\s*([0-9.eE+-]+)\s*([a-zA-Z]*s)\s*'
    r'\(\s*([0-9.eE+-]+)\s*([a-zA-Z]?)\s*%\s*\))?'
)
RE_PSS_ITER = re.compile(r'pss:\s*.*?(?:iteration|iter)\s*[=:#]?\s*(\d+)', re.I)
RE_HB_ITER = re.compile(r'\bhb:\s*.*?(?:iteration|iter)\s*[=:#]?\s*(\d+)', re.I)
RE_ANALYSIS_HDR = re.compile(
    r'^\s*(Transient Analysis|DC Analysis|AC Analysis|Periodic Steady-State|Harmonic Balance|'
    r'S-Parameter Analysis|Noise Analysis|Stability Analysis|Monte Carlo)\b',
    re.I,
)
RE_READING = re.compile(r'Reading file:\s*(.+)')
RE_COMPLETES = re.compile(r'spectre completes with|Total time required', re.I)

GENERIC_DIRS = set([
    'psf', 'netlist', 'raw', 'log', 'logs', 'sim', 'out', 'run', 'runs',
    'simulation', 'spectre', 'work', 'tmp', 'data', 'results', 'maestro',
])

IGNORED_IDLE_COMMS = set([
    'sshd', 'bash', 'sh', 'zsh', 'csh', 'tcsh', 'fish', 'tmux', 'screen',
    'dbus-daemon', 'systemd', 'sd-pam', 'sftp-server', 'sleep',
])


def parse_si_val(num_str, prefix):
    try:
        return float(num_str) * SI_SCALE.get(prefix, 1.0)
    except Exception:
        return 0.0


def fmt_si_time(sec):
    if sec is None or sec <= 0.0:
        return ''
    units = [
        (1.0, 's'),
        (1e-3, 'ms'),
        (1e-6, 'us'),
        (1e-9, 'ns'),
        (1e-12, 'ps'),
        (1e-15, 'fs'),
    ]
    for scale, u in units:
        if sec >= scale * 0.995:
            val = sec / scale
            if val >= 100.0:
                return '{:.0f} {}'.format(val, u)
            elif val >= 10.0:
                return '{:.1f} {}'.format(val, u)
            else:
                return '{:.2f} {}'.format(val, u)
    return '{:.2g} s'.format(sec)


def fmt_sim_pair(t_now, t_stop):
    if t_now is None or t_now < 0:
        return ''
    if t_stop is None or t_stop <= 0:
        return fmt_si_time(t_now)
    units = [
        (1.0, 's'),
        (1e-3, 'ms'),
        (1e-6, 'us'),
        (1e-9, 'ns'),
        (1e-12, 'ps'),
        (1e-15, 'fs'),
    ]
    chosen_s, chosen_u = 1.0, 's'
    for scale, u in units:
        if t_stop >= scale * 0.995:
            chosen_s, chosen_u = scale, u
            break
    a = t_now / chosen_s
    b = t_stop / chosen_s
    def _f(v):
        if v >= 100.0:
            return '{:.0f}'.format(v)
        if v >= 10.0:
            return '{:.1f}'.format(v)
        return '{:.2f}'.format(v)
    return '{} / {} {}'.format(_f(a), _f(b), chosen_u)


def extract_job_name(log_path, cwd_path, comm):
    target = log_path or cwd_path or ''
    if target:
        parts = [p for p in target.replace('\\', '/').split('/') if p]
        for i, p in enumerate(parts):
            if p == 'results' and i + 4 < len(parts) and parts[i + 1] == 'maestro':
                pt = parts[i + 3]
                test_seg = parts[i + 4]
                if ':' in test_seg:
                    segs = [s for s in test_seg.split(':') if s]
                    tb = segs[1] if len(segs) >= 2 else segs[0]
                else:
                    tb = test_seg
                if pt.isdigit():
                    return '{}#{}'.format(tb, pt)
                return tb
        dir_parts = parts[:-1] if log_path else parts
        for seg in reversed(dir_parts):
            low = seg.lower()
            if low in GENERIC_DIRS:
                continue
            if seg.startswith('Interactive.') or seg.startswith('ExplorerRun.'):
                continue
            return seg
    return comm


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


def parse_spectre_tail(log_path):
    if not log_path:
        return None
    try:
        handle = os.open(log_path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY)
        with os.fdopen(handle, 'rb') as f:
            st = os.fstat(handle)
            if st.st_uid != MY_UID or not stat.S_ISREG(st.st_mode):
                return None
            sz = st.st_size
            if sz > 10240:
                f.seek(sz - 10240)
            chunk = f.read(10240).decode('utf-8', 'replace')
    except Exception:
        return None

    lines = chunk.splitlines()
    tran_match = None
    tran_idx = -1
    for idx in range(len(lines) - 1, -1, -1):
        m = RE_TRAN.search(lines[idx])
        if m:
            tran_match = m
            tran_idx = idx
            break

    for idx in range(len(lines) - 1, max(-1, tran_idx), -1):
        if RE_COMPLETES.search(lines[idx]):
            return {
                'stage': 'done',
                'stage_detail': '收尾写出中',
                'pct': 100.0,
                'sim_time_s': None,
                't_stop_s': None,
                'step_s': None,
                'step_pct': None,
                'log_mtime': st.st_mtime,
            }

    if tran_match is not None:
        t_num, t_unit, p_num, p_pref, s_num, s_unit, sp_num, sp_pref = tran_match.groups()
        t_pref = t_unit[:-1] if len(t_unit) > 1 else ''
        sim_time_s = parse_si_val(t_num, t_pref)
        pct = parse_si_val(p_num, p_pref)
        pct = max(0.0, min(100.0, pct))
        t_stop_s = (sim_time_s / (pct / 100.0)) if (pct > 1e-9 and sim_time_s > 0.0) else None

        step_s = None
        step_pct = None
        if s_num is not None and s_unit is not None:
            st_pref = s_unit[:-1] if len(s_unit) > 1 else ''
            step_s = parse_si_val(s_num, st_pref)
        if sp_num is not None:
            step_pct = parse_si_val(sp_num, sp_pref or '')

        return {
            'stage': 'tran' if pct >= 0.5 else 'tran_init',
            'stage_detail': '瞬态仿真',
            'pct': pct,
            'sim_time_s': sim_time_s,
            't_stop_s': t_stop_s,
            'step_s': step_s,
            'step_pct': step_pct,
            'log_mtime': st.st_mtime,
        }

    for idx in range(len(lines) - 1, -1, -1):
        ln = lines[idx]
        mp = RE_PSS_ITER.search(ln)
        if mp:
            return {
                'stage': 'pss',
                'stage_detail': 'PSS 迭代 #{}'.format(mp.group(1)),
                'pct': None, 'sim_time_s': None, 't_stop_s': None,
                'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
            }
        mh = RE_HB_ITER.search(ln)
        if mh:
            return {
                'stage': 'pss',
                'stage_detail': 'HB 迭代 #{}'.format(mh.group(1)),
                'pct': None, 'sim_time_s': None, 't_stop_s': None,
                'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
            }
        ma = RE_ANALYSIS_HDR.search(ln)
        if ma:
            tag = ma.group(1).lower()
            if 'transient' in tag:
                return {
                    'stage': 'tran_init', 'stage_detail': '瞬态初始化',
                    'pct': 0.0, 'sim_time_s': 0.0, 't_stop_s': None,
                    'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
                }
            if 'periodic' in tag:
                return {
                    'stage': 'pss', 'stage_detail': 'PSS 求解中',
                    'pct': None, 'sim_time_s': None, 't_stop_s': None,
                    'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
                }
            if 'harmonic' in tag:
                return {
                    'stage': 'pss', 'stage_detail': 'HB 求解中',
                    'pct': None, 'sim_time_s': None, 't_stop_s': None,
                    'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
                }
            if 'dc' in tag:
                return {
                    'stage': 'dc', 'stage_detail': 'DC 工作点',
                    'pct': None, 'sim_time_s': None, 't_stop_s': None,
                    'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
                }
            if 'ac' in tag:
                return {
                    'stage': 'ac', 'stage_detail': 'AC 扫描中',
                    'pct': None, 'sim_time_s': None, 't_stop_s': None,
                    'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
                }
            return {
                'stage': 'other', 'stage_detail': ma.group(1)[:14],
                'pct': None, 'sim_time_s': None, 't_stop_s': None,
                'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
            }
        if RE_READING.search(ln):
            return {
                'stage': 'init', 'stage_detail': '加载网表/模型',
                'pct': None, 'sim_time_s': None, 't_stop_s': None,
                'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
            }

    return {
        'stage': 'init', 'stage_detail': '初始化中',
        'pct': None, 'sim_time_s': None, 't_stop_s': None,
        'step_s': None, 'step_pct': None, 'log_mtime': st.st_mtime,
    }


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
            'samples': collections.deque(maxlen=60),
            'last_pct': None,
            'last_move_t': now_mono,
            'ema_rate': None,
            'tran_first_t': None,
            'tran_first_pct': None,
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

    parsed = parse_spectre_tail(st['log_path']) if st['log_path'] else None
    if parsed is None:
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
        eta_s = 0.0
    elif pct is not None and stage in ('tran', 'tran_init'):
        if st['tran_first_t'] is None:
            st['tran_first_t'] = now_mono
            st['tran_first_pct'] = pct
            st['last_pct'] = pct
            st['last_move_t'] = now_mono

        if st['last_pct'] is not None and pct + 2.0 < st['last_pct']:
            st['samples'].clear()
            st['ema_rate'] = None
            st['tran_first_t'] = now_mono
            st['tran_first_pct'] = pct
            st['last_move_t'] = now_mono

        if st['last_pct'] is None or pct > st['last_pct'] + 1e-6:
            st['last_pct'] = pct
            st['last_move_t'] = now_mono

        st['samples'].append((now_mono, pct))
        while len(st['samples']) > 2 and (now_mono - st['samples'][0][0]) > 90.0:
            st['samples'].popleft()

        if st['tran_first_pct'] is not None and st['tran_first_pct'] < 0.5:
            tran_elapsed = max(1.0, now_mono - st['tran_first_t'])
        else:
            setup_est = min(4.0, elapsed_s * 0.15)
            tran_elapsed = max(1.0, elapsed_s - setup_est)

        if pct >= 0.5 and elapsed_s >= 6.0:
            r_overall = pct / tran_elapsed
            r_blend = r_overall

            if len(st['samples']) >= 3:
                t0_w, p0_w = st['samples'][0]
                dt_w = now_mono - t0_w
                dp_w = pct - p0_w
                if dt_w >= 12.0 and dp_w > 0.02:
                    r_recent = dp_w / dt_w
                    r_blend = 0.45 * r_overall + 0.55 * r_recent
                elif dt_w >= 12.0 and dp_w <= 0.005:
                    stall_sec = now_mono - st['last_move_t']
                    decay = tran_elapsed / (tran_elapsed + stall_sec)
                    r_blend = r_overall * max(0.25, decay)

            if st['ema_rate'] is None:
                st['ema_rate'] = r_blend
            else:
                st['ema_rate'] = 0.32 * r_blend + 0.68 * st['ema_rate']

            eff_rate = max(1e-6, st['ema_rate'])
            raw_eta = max(0.0, (100.0 - pct) / eff_rate)
            eta_s = min(raw_eta, 7.0 * 86400.0)
            stage = 'tran'
        else:
            stage = 'tran_init'

        stall_dur = now_mono - st['last_move_t']
        if pct > 0.5 and pcores >= 0.5 and stall_dur >= 25.0:
            slow_step = True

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
        'pct': round(pct, 2) if pct is not None else None,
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
        'sim_jobs': active_items[:8],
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


@dataclass
class JobItem:
    """Active user job: either an EDA simulation (Spectre/APS/Calibre) or general Linux process."""

    pid: int
    comm: str
    name: str
    cores: float
    nlwp: int
    rss_mb: float
    elapsed_s: float = 0.0
    kind: str = "eda"            # eda | process
    stage: str = "unknown"       # tran | tran_init | pss | dc | ac | init | done | other | process | unknown
    stage_detail: str = ""
    pct: Optional[float] = None
    sim_time_str: str = ""
    step_str: str = ""
    slow_step: bool = False
    eta_s: Optional[float] = None


# Backwards-friendly alias
SimJobItem = JobItem


@dataclass
class ServerSnapshot:
    """Single point-in-time server telemetry frame (zero hardcoded personal defaults)."""

    connected: bool = False
    status_text: str = "连接中..."
    error_text: str = ""
    rtt_ms: float = 0.0
    local_time: float = 0.0
    is_demo: bool = False

    hostname: str = ""
    host: str = ""
    username: str = ""
    logical_cpus: int = 1
    physical_cores: int = 1
    cpu_model: str = ""

    total_pct: float = 0.0
    iowait_pct: float = 0.0
    total_cores: float = 0.0
    my_cores: float = 0.0
    my_pct: float = 0.0
    other_cores: float = 0.0
    idle_cores: float = 0.0

    load1: float = 0.0
    load5: float = 0.0
    load15: float = 0.0
    procs_run: int = 0
    procs_tot: int = 0

    mem_total_gb: float = 0.0
    mem_used_gb: float = 0.0
    mem_avail_gb: float = 0.0
    mem_pct: float = 0.0

    jobs_mode: str = "idle"      # eda | process | idle
    spectre_cnt: int = 0
    spectre_cores: float = 0.0
    virtuoso_cnt: int = 0
    virtuoso_cores: float = 0.0
    calibre_cnt: int = 0
    calibre_cores: float = 0.0
    batch_eta_s: Optional[float] = None
    total_sim_jobs: int = 0
    sim_jobs: List[JobItem] = field(default_factory=list)


def _friendly_ssh_error(exc: Exception) -> Tuple[str, str]:
    """Map Paramiko/socket exceptions to concise Chinese status badges & readable messages."""
    if isinstance(exc, (ValueError, FileNotFoundError, PermissionError)):
        return "配置错误", "请检查主机、密钥及 known_hosts 文件与权限"
    if isinstance(exc, paramiko.PasswordRequiredException):
        return "需密钥口令", "私钥已加密，请在连接设置中输入内存口令或启用 SSH Agent"
    if isinstance(exc, paramiko.BadHostKeyException):
        return "指纹不匹配", "主机指纹变更或与 known_hosts 不一致"
    if isinstance(exc, paramiko.AuthenticationException):
        return "认证失败", "SSH 认证被拒绝，请检查用户名、私钥、SSH Agent 或密码"
    if isinstance(exc, paramiko.SSHException):
        msg = str(exc)
        if "not found in known_hosts" in msg.lower() or "unknown" in msg.lower():
            return "未知主机", "严格指纹校验已开启：主机不在 known_hosts 中"
        return "SSH 错误", "SSH 握手或通道异常"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "连接超时", "连接远端服务器超时，请检查主机地址、端口与网络可达性"
    if isinstance(exc, socket.gaierror):
        return "解析失败", "无法解析主机名，请检查主机地址或 ~/.ssh/config"
    if isinstance(exc, ConnectionRefusedError):
        return "拒绝连接", "目标主机拒绝 SSH 连接，请确认端口与 sshd 服务状态"
    return "连接异常", "无法完成安全连接或读取数据"


def _frame(channel, limit=65536, timeout=12.0):
    """Bound elapsed time and aggregate stdout/stderr, even for trickle input."""
    deadline = time.monotonic() + timeout
    data = bytearray()
    errors = 0
    while time.monotonic() < deadline:
        if channel.recv_stderr_ready():
            errors += len(channel.recv_stderr(4096))
            if errors > 8192:
                raise ValueError("Excess stderr")
        if channel.recv_ready():
            chunk = channel.recv(min(4096, limit + 1 - len(data)))
            if not chunk:
                raise EOFError()
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError("Oversize frame")
            if b"\n" in chunk:
                if data.count(b"\n") != 1 or not data.endswith(b"\n"):
                    raise ValueError("Unexpected data")
                return data.decode("utf-8")
        elif channel.closed or channel.eof_received:
            raise EOFError()
        else:
            time.sleep(0.01)
    raise TimeoutError()


def _decode_frame(raw):
    def validate(item, depth=0):
        if depth > 4:
            raise ValueError("Invalid nesting")
        if isinstance(item, dict):
            if len(item) > 64:
                raise ValueError("Oversize object")
            for key, value in item.items():
                validate(key, depth + 1)
                validate(value, depth + 1)
        elif isinstance(item, list):
            if len(item) > 8:
                raise ValueError("Oversize list")
            for value in item:
                validate(value, depth + 1)
        elif isinstance(item, str):
            if len(item) > 256 or not item.isprintable():
                raise ValueError("Invalid text")
        elif isinstance(item, (float, int)):
            if not math.isfinite(item) or abs(item) > 10**15:
                raise ValueError("Invalid number")
    if len(raw) > 65536:
        raise ValueError("Oversize data")
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("Invalid frame")
    validate(obj)
    return obj


def _exec(client, command, timeout):
    # Channel.exec_command waits for server acknowledgement independently of recv timeouts.
    guard = threading.Timer(timeout, client.close)
    guard.daemon = True
    guard.start()
    try:
        return client.exec_command(command, timeout=timeout, get_pty=False)
    finally:
        guard.cancel()


def _load_trust(client, path):
    # Paramiko's file loader silently skips some malformed or unsupported entries.
    store = client.get_host_keys()
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            fields = line.strip().split()
            if not fields or fields[0].startswith("#"):
                continue
            if len(fields) < 3 or fields[0].startswith("@"):
                raise ValueError("Invalid or unsupported known_hosts record")
            entry = paramiko.hostkeys.HostKeyEntry.from_line(" ".join(fields[:3]))
            if entry is None or not entry.valid:
                raise ValueError("Unsupported host key")
            for name in entry.hostnames:
                current = store.lookup(name)
                kind = entry.key.get_name()
                if current and kind in current and current[kind] != entry.key:
                    raise ValueError("Conflicting host keys")
                store.add(name, kind, entry.key)


def open_ssh_client(
    profile: ServerProfile,
    password: str = "",
    passphrase: str = "",
    timeout: float = 8.0,
) -> paramiko.SSHClient:
    """Create and connect a Paramiko SSHClient honoring profile auth and host-key policies."""
    resolved = profile.resolved()
    if not resolved.host or not resolved.username:
        raise ValueError("服务器主机地址或用户名未配置")

    if not re.fullmatch(r"[\w.:%-]+", resolved.host):
        raise ValueError("Invalid hostname")
    kh = resolved.effective_known_hosts_path()
    if not kh.is_file():
        raise FileNotFoundError("Missing known_hosts")

    connect_kwargs = dict(
        hostname=resolved.host,
        port=resolved.port,
        username=resolved.username,
        timeout=timeout,
        channel_timeout=timeout,
        banner_timeout=timeout,
        auth_timeout=timeout,
        compress=True,
    )

    auth = resolved.auth_method
    key_file = resolved.key_filename if resolved.key_filename else None

    if auth == "password":
        if not password:
            raise paramiko.AuthenticationException("密码登录模式需要在连接设置中输入运行时密码")
        connect_kwargs.update(
            password=password,
            allow_agent=False,
            look_for_keys=False,
        )
    elif auth == "agent":
        connect_kwargs.update(
            allow_agent=True,
            look_for_keys=False,
        )
    elif auth == "key":
        if not key_file or not Path(key_file).is_file():
            raise FileNotFoundError("未找到 SSH 私钥文件")
        connect_kwargs.update(
            key_filename=key_file,
            passphrase=passphrase or None,
            allow_agent=False,
            look_for_keys=False,
        )
    else:
        # auto: prefer explicit key if present, plus SSH Agent and ~/.ssh defaults
        if key_file and Path(key_file).is_file():
            connect_kwargs["key_filename"] = key_file
        if passphrase:
            connect_kwargs["passphrase"] = passphrase
        connect_kwargs.update(
            allow_agent=True,
            look_for_keys=True,
        )

    client = paramiko.SSHClient()
    try:
        # An explicit file is an independent trust store.
        try:
            _load_trust(client, kh)
        except Exception:
            raise ValueError("Cannot load known_hosts") from None
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        client.connect(**connect_kwargs)
        transport = client.get_transport()
        if transport is not None:
            transport.set_keepalive(15)
        return client
    except Exception:
        client.close()
        raise


def test_ssh_connection(
    profile: ServerProfile,
    password: str = "",
    passphrase: str = "",
    timeout: float = 8.0,
) -> Tuple[bool, str]:
    """Run a fast read-only SSH & python3 availability check for the Settings dialog."""
    client: Optional[paramiko.SSHClient] = None
    t0 = time.perf_counter()
    try:
        client = open_ssh_client(profile, password=password, passphrase=passphrase, timeout=timeout)
        probe_cmd = (
            'python3 -I -B -S -c "import signal;signal.alarm(8);import json,os,platform,socket;'
            'print(json.dumps({\'host\':socket.gethostname(),\'cpus\':os.cpu_count() or 1,'
            '\'py\':platform.python_version(),\'sys\':platform.system()}))"'
        )
        _, stdout, _ = _exec(client, probe_cmd, timeout)
        info = _decode_frame(_frame(stdout.channel, 4096, timeout))
        if info.get("sys") != "Linux":
            return False, "远端系统不兼容，需要 Linux /proc"
        return True, f"连接成功 · Linux · {(time.perf_counter() - t0) * 1000:.0f} ms"
    except Exception as exc:
        short, detail = _friendly_ssh_error(exc)
        return False, f"{short}：{detail}"
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


class SSHMetricsCollector:
    """Background thread maintaining 1 persistent read-only SSH stream to the active server."""

    def __init__(
        self,
        cfg: AppConfig,
        on_snapshot: Callable[[ServerSnapshot], None],
        credentials: Optional[RuntimeCredentials] = None,
    ) -> None:
        self.cfg = cfg
        self._credentials = credentials or RuntimeCredentials()
        self._on_snapshot = on_snapshot
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._reconnect_evt = threading.Event()
        self._paused = False
        self._interval = cfg.refresh_interval
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._client: Optional[paramiko.SSHClient] = None
        self._channel: Optional[paramiko.Channel] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, name="simorb-ssh", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        self._wake_evt.set()
        self._close_connection()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def update_config(self, cfg: AppConfig, credentials: Optional[RuntimeCredentials] = None) -> None:
        with self._lock:
            self.cfg = cfg
            self._interval = max(0.5, min(30.0, float(cfg.refresh_interval)))
            if credentials is not None:
                self._credentials = credentials
        self.trigger_reconnect()

    def set_interval(self, seconds: float) -> None:
        with self._lock:
            self._interval = max(0.5, min(30.0, float(seconds)))
        self._wake_evt.set()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
        self._wake_evt.set()

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def trigger_refresh(self) -> None:
        self._wake_evt.set()

    def trigger_reconnect(self) -> None:
        self._reconnect_evt.set()
        self._wake_evt.set()

    def _active_profile(self) -> Optional[ServerProfile]:
        with self._lock:
            prof = self.cfg.get_active_profile()
            return prof

    def _emit_status(self, status: str, error: str = "") -> None:
        prof = self._active_profile()
        snap = ServerSnapshot(
            connected=False,
            status_text=status,
            error_text=error,
            local_time=time.time(),
            host=prof.host if prof else "",
            hostname=prof.display_name() if prof else "SimOrb",
            username=prof.username if prof else "",
        )
        self._on_snapshot(snap)

    def _close_connection(self) -> None:
        ch = self._channel
        self._channel = None
        if ch is not None:
            try:
                if not ch.closed:
                    ch.settimeout(0.25)
                    ch.sendall(b"q\n")
            except Exception:
                pass
            try:
                ch.close()
            except Exception:
                pass
        cli = self._client
        self._client = None
        if cli is not None:
            try:
                cli.close()
            except Exception:
                pass

    def _connect_and_start_probe(self, profile: ServerProfile):
        self._close_connection()
        password, passphrase = self._credentials.get(profile.credential_key())
        client = open_ssh_client(profile, password=password, passphrase=passphrase, timeout=8.0)
        self._client = client
        # Only fixed source and a boolean flag cross the command boundary.
        b64 = base64.b64encode(REMOTE_PROBE_PY.encode("utf-8")).decode("ascii")
        eda_flag = "1" if profile.enable_eda_plugin else "0"
        remote_cmd = (
            f'python3 -I -B -S -u -c "import signal;signal.alarm(25);import base64,os,sys;os.environ[\'SIMORB_EDA_PLUGIN\']=\'{eda_flag}\';'
            'ns={};exec(base64.b64decode(sys.stdin.readline(131072)).decode(),ns,ns)"'
        )
        try:
            if self._stop_evt.is_set():
                raise EOFError()
            stdin, stdout, stderr = _exec(client, remote_cmd, 8.0)
            self._channel = stdout.channel
            stdout.channel.settimeout(12.0)
            stdin.write(b64 + "\n")
            stdin.flush()
        except Exception:
            self._close_connection()
            raise
        return stdin, stdout, stderr

    def _parse_line(self, profile: ServerProfile, raw_line: str, rtt_ms: float) -> ServerSnapshot:
        d = _decode_frame(raw_line)
        if not isinstance(d.get("static"), dict) or not isinstance(d.get("total_pct"), (float, int)):
            raise ValueError("Invalid snapshot")
        if not 0 <= d["total_pct"] <= 100:
            raise ValueError("Invalid utilization")
        st = d.get("static", {})
        load = d.get("load", [0.0, 0.0, 0.0])
        eda = d.get("eda", {})
        entries = d.get("sim_jobs", [])
        if not isinstance(entries, list) or not isinstance(load, list) or not isinstance(eda, dict):
            raise ValueError("Invalid snapshot shape")
        for block in (st, eda, *entries):
            if not isinstance(block, dict):
                raise ValueError("Invalid record")
        text_keys = {"hostname", "cpu_model", "comm", "name", "stage", "kind",
                     "stage_detail", "sim_time_str", "step_str", "jobs_mode"}
        for block in (d, st, eda, *entries):
            for key, value in block.items():
                if block is d and key in ("static", "load", "eda", "sim_jobs"):
                    continue
                if key in text_keys:
                    if not isinstance(value, str):
                        raise ValueError("Invalid text field")
                elif value is not None and not isinstance(value, (int, float)):
                    raise ValueError("Invalid numeric field")
        if not 1 <= (st.get("logical_cpus") or 1) <= 1048576:
            raise ValueError("Invalid CPU count")
        for entry in entries:
            if not isinstance(entry.get("pid"), int) or entry["pid"] < 1:
                raise ValueError("Invalid process ID")
            if entry.get("pct") is not None and not 0 <= entry["pct"] <= 100:
                raise ValueError("Invalid job percentage")
        if any(not isinstance(v, (int, float)) for v in load):
            raise ValueError("Invalid load")
        jobs = [
            JobItem(
                pid=int(p["pid"]),
                comm=str(p.get("comm", "")),
                name=str(p.get("name") or p.get("comm") or "job"),
                cores=float(p.get("cores", 0.0)),
                nlwp=int(p.get("nlwp", 1)),
                rss_mb=float(p.get("rss_mb", 0.0)),
                elapsed_s=float(p.get("elapsed_s", 0.0)),
                kind=str(p.get("kind", "eda")),
                stage=str(p.get("stage", "unknown")),
                stage_detail=str(p.get("stage_detail", "")),
                pct=float(p["pct"]) if p.get("pct") is not None else None,
                sim_time_str=str(p.get("sim_time_str", "")),
                step_str=str(p.get("step_str", "")),
                slow_step=bool(p.get("slow_step", False)),
                eta_s=float(p["eta_s"]) if p.get("eta_s") is not None else None,
            )
            for p in d.get("sim_jobs", [])
        ]
        batch_eta_raw = eda.get("batch_eta_s")
        logical_cpus = max(1, int(st.get("logical_cpus") or 1))
        physical_cores = max(1, int(st.get("physical_cores") or max(1, logical_cpus // 2)))

        return ServerSnapshot(
            connected=True,
            status_text="已连接",
            error_text="",
            rtt_ms=rtt_ms,
            local_time=time.time(),
            hostname=str(st.get("hostname") or profile.display_name()),
            host=profile.host,
            username=profile.username,
            logical_cpus=logical_cpus,
            physical_cores=physical_cores,
            cpu_model=str(st.get("cpu_model") or ""),
            total_pct=float(d.get("total_pct", 0.0)),
            iowait_pct=float(d.get("iowait_pct", 0.0)),
            total_cores=float(d.get("total_cores", 0.0)),
            my_cores=float(d.get("my_cores", 0.0)),
            my_pct=float(d.get("my_pct", 0.0)),
            other_cores=float(d.get("other_cores", 0.0)),
            idle_cores=float(d.get("idle_cores", 0.0)),
            load1=float(load[0]) if len(load) > 0 else 0.0,
            load5=float(load[1]) if len(load) > 1 else 0.0,
            load15=float(load[2]) if len(load) > 2 else 0.0,
            procs_run=int(d.get("procs_run", 0)),
            procs_tot=int(d.get("procs_tot", 0)),
            mem_total_gb=float(d.get("mem_total_gb", 0.0)),
            mem_used_gb=float(d.get("mem_used_gb", 0.0)),
            mem_avail_gb=float(d.get("mem_avail_gb", 0.0)),
            mem_pct=float(d.get("mem_pct", 0.0)),
            jobs_mode=str(d.get("jobs_mode") or ("eda" if jobs else "idle")),
            spectre_cnt=int(eda.get("spectre_cnt", 0)),
            spectre_cores=float(eda.get("spectre_cores", 0.0)),
            virtuoso_cnt=int(eda.get("virtuoso_cnt", 0)),
            virtuoso_cores=float(eda.get("virtuoso_cores", 0.0)),
            calibre_cnt=int(eda.get("calibre_cnt", 0)),
            calibre_cores=float(eda.get("calibre_cores", 0.0)),
            batch_eta_s=float(batch_eta_raw) if batch_eta_raw is not None else None,
            total_sim_jobs=int(eda.get("total_sim_jobs", len(jobs))),
            sim_jobs=jobs,
        )

    def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stop_evt.is_set():
            self._reconnect_evt.clear()
            profile = self._active_profile()
            if profile is None or not profile.is_configured():
                self._close_connection()
                self._emit_status("未配置", "请右键打开「连接设置」配置服务器")
                self._wake_evt.wait(timeout=3.0)
                self._wake_evt.clear()
                continue

            self._emit_status("连接中...")
            try:
                t0 = time.perf_counter()
                stdin, stdout, _stderr = self._connect_and_start_probe(profile)
                line = _frame(stdout.channel)
                if not line:
                    raise EOFError("远端采集脚本意外退出（请确认远端已安装 python3）")
                rtt_ms = max(1.0, (time.perf_counter() - t0) * 1000.0 - 250.0)
                self._on_snapshot(self._parse_line(profile, line, rtt_ms))
                backoff = 1.0

                while not self._stop_evt.is_set() and not self._reconnect_evt.is_set():
                    with self._lock:
                        interval = self._interval
                        paused = self._paused

                    remaining = 10.0 if paused else interval
                    while remaining > 10 and not self._wake_evt.wait(10):
                        stdin.write("ping\n")
                        stdin.flush()
                        remaining -= 10
                    self._wake_evt.wait(timeout=min(remaining, 10))
                    self._wake_evt.clear()

                    if self._stop_evt.is_set() or self._reconnect_evt.is_set():
                        break

                    with self._lock:
                        paused = self._paused
                    if paused:
                        self._close_connection()
                        while not self._stop_evt.is_set() and not self._reconnect_evt.is_set():
                            with self._lock:
                                if not self._paused:
                                    break
                            self._wake_evt.wait(timeout=0.5)
                            self._wake_evt.clear()
                        break

                    t_req = time.perf_counter()
                    stdin.write("\n")
                    stdin.flush()
                    line = _frame(stdout.channel)
                    if not line:
                        raise EOFError("SSH 数据流中断")
                    rtt_ms = (time.perf_counter() - t_req) * 1000.0
                    self._on_snapshot(self._parse_line(profile, line, rtt_ms))

            except Exception as exc:
                self._close_connection()
                if self._stop_evt.is_set():
                    break
                if self._reconnect_evt.is_set():
                    backoff = 1.0
                    continue
                short, detail = _friendly_ssh_error(exc)
                if isinstance(exc, (paramiko.SSHException, FileNotFoundError, PermissionError, ValueError)):
                    self._emit_status(short, detail)
                    while not self._stop_evt.is_set() and not self._reconnect_evt.is_set():
                        self._wake_evt.wait()
                        self._wake_evt.clear()
                    continue
                wait_sec = backoff
                self._emit_status(short if wait_sec >= 8.0 else f"重连({int(backoff)}s)", detail)
                self._wake_evt.wait(timeout=wait_sec)
                self._wake_evt.clear()
                backoff = min(10.0, backoff * 1.8)

        self._close_connection()

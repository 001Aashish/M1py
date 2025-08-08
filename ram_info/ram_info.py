#!/usr/bin/env python3
"""
RAM Info: Prints total installed RAM (GB), real-time usage snapshot, type, and speed.

- Total uses psutil if available, with OS fallbacks when missing.
- Real-time usage uses psutil.virtual_memory() (total, used, free, percent).
- Type/Speed use best-effort OS-specific methods:
  Linux: dmidecode (preferred), lshw (fallback)
  Windows: PowerShell CIM Win32_PhysicalMemory
  macOS: system_profiler SPMemoryDataType

Notes:
- On Linux, reading detailed DIMM info may require root. If dmidecode is present but
  permission is denied, the script will attempt a non-interactive sudo (-n) call.
- If tools are unavailable or permissions are insufficient, Type/Speed may be "Unknown".

CLI:
- Use `--json` to output a structured JSON object for easy parsing/logging.
 - Use `--plot-ram-slots` to save a simple bar chart comparing slot sizes and speeds.
"""

import platform
import re
import shutil
import subprocess
from collections import Counter
import argparse
import json

try:
    import psutil
    HAS_PSUTIL = True
except Exception:
    psutil = None  # type: ignore
    HAS_PSUTIL = False


def _bytes_to_gb(n: int) -> float:
    return round(n / (1024 ** 3), 2)


def get_total_ram_gb() -> float | None:
    # Prefer psutil if available
    if HAS_PSUTIL:
        try:
            return _bytes_to_gb(psutil.virtual_memory().total)  # type: ignore[attr-defined]
        except Exception:
            pass

    osname = platform.system()

    # Linux: read /proc/meminfo
    if osname == 'Linux':
        try:
            with open('/proc/meminfo', 'r', encoding='utf-8') as f:
                for line in f:
                    if line.startswith('MemTotal:'):
                        kb = int(re.findall(r"(\d+)", line)[0])
                        return _bytes_to_gb(kb * 1024)
        except Exception:
            pass

    # macOS: sysctl hw.memsize
    if osname == 'Darwin':
        rc, out, err = _run(['sysctl', '-n', 'hw.memsize'])
        if rc == 0 and out.strip():
            try:
                # Output is bytes
                return _bytes_to_gb(int(re.findall(r'(\d+)', out)[0]))
            except Exception:
                pass

    # Windows: CIM Win32_ComputerSystem TotalPhysicalMemory
    if osname == 'Windows':
        ps = shutil.which('powershell') or shutil.which('pwsh')
        if ps:
            rc, out, err = _run([ps, '-NoProfile', '-Command', '(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory'])
            if rc == 0 and out.strip():
                try:
                    return _bytes_to_gb(int(re.findall(r'(\d+)', out)[0]))
                except Exception:
                    pass

    return None


def get_ram_usage_snapshot() -> dict[str, float] | None:
    """
    Return a real-time RAM usage snapshot using psutil.virtual_memory().
    Values are in GB (except 'percent'), rounded to two decimals.
    """
    if not HAS_PSUTIL:
        return None
    try:
        vm = psutil.virtual_memory()  # type: ignore[attr-defined]
        return {
            "total_gb": _bytes_to_gb(vm.total),
            "used_gb": _bytes_to_gb(vm.used),
            "free_gb": _bytes_to_gb(vm.free),
            "percent": round(float(vm.percent), 1),
        }
    except Exception:
        return None


def _run(cmd: list[str]) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
        return p.returncode, p.stdout or "", p.stderr or ""
    except Exception as e:
        return -1, "", str(e)


def _parse_speed_value(text: str) -> int | None:
    if not text:
        return None
    if 'unknown' in text.lower():
        return None
    text = text.replace(',', ' ').strip()
    m = re.search(r"(\d{3,5})", text)
    if not m:
        return None
    try:
        return int(m.group(1))
    except Exception:
        return None


def _parse_size_gb_value(text: str) -> float | None:
    """Parse size text like '16384 MB', '16 GB', '8192MiB', '4GiB' -> GB float."""
    if not text:
        return None
    s = text.strip()
    if any(k in s for k in ["No Module Installed", "Not Installed", "Empty", "Unknown", "N/A"]):
        return 0.0
    # Normalize spacing and units
    s = s.replace('GiB', ' GB').replace('MiB', ' MB').replace('KiB', ' KB')
    s = s.replace('GB', ' GB').replace('MB', ' MB').replace('KB', ' KB')
    m = re.search(r"(\d+(?:\.\d+)?)\s*(GB|MB|KB)", s, flags=re.I)
    if not m:
        # Sometimes dmidecode reports size as bytes like '17179869184 bytes'
        m2 = re.search(r"(\d{5,})\s*bytes", s, flags=re.I)
        if m2:
            try:
                return round(int(m2.group(1)) / (1024 ** 3), 2)
            except Exception:
                return None
        return None
    try:
        val = float(m.group(1))
        unit = m.group(2).upper()
        if unit == 'GB':
            return round(val, 2)
        if unit == 'MB':
            return round(val / 1024.0, 2)
        if unit == 'KB':
            return round(val / (1024.0 * 1024.0), 2)
        return None
    except Exception:
        return None


def _summarize_types(types: list[str]) -> str | None:
    if not types:
        return None
    c = Counter(types)
    top_count = c.most_common(1)[0][1]
    top_types = [t for t, cnt in c.items() if cnt == top_count]

    def gen_key(t: str) -> int:
        m = re.search(r"(\d+)", t)
        return int(m.group(1)) if m else 0

    chosen = sorted(top_types, key=gen_key, reverse=True)[0]
    return chosen


def _summarize_speed(speeds: list[int]) -> int | None:
    if not speeds:
        return None
    c = Counter(speeds)
    return c.most_common(1)[0][0]


# ---------------- Linux ----------------

def _parse_dmidecode(text: str) -> tuple[str | None, int | None]:
    types: list[str] = []
    speeds: list[int] = []

    # Split blocks on blank lines and scan Memory Device sections
    for block in re.split(r"\n\s*\n", text):
        if 'Memory Device' not in block:
            continue
        # Skip empty slots
        if re.search(r"^\s*Size:\s*No Module Installed", block, flags=re.M):
            continue

        # Type
        m = re.search(r"^\s*Type:\s*([^\n]+)", block, flags=re.M)
        if m:
            t = m.group(1).strip()
            if t and t not in ("Unknown", "Other"):
                m2 = re.search(r"(LPDDR\d|DDR\d)", t, flags=re.I)
                types.append(m2.group(1).upper() if m2 else t)

        # Speed (prefer configured speed)
        m = re.search(r"^\s*Configured Memory Speed:\s*([^\n]+)", block, flags=re.M)
        if not m:
            m = re.search(r"^\s*Speed:\s*([^\n]+)", block, flags=re.M)
        if m:
            spd = _parse_speed_value(m.group(1).strip())
            if spd:
                speeds.append(spd)

    return _summarize_types(types), _summarize_speed(speeds)


def _parse_dmidecode_slots(text: str) -> list[dict[str, object]]:
    """Extract per-slot info from dmidecode -t memory output."""
    slots: list[dict[str, object]] = []
    for block in re.split(r"\n\s*\n", text):
        if 'Memory Device' not in block:
            continue
        # Slot name
        slot: str | None = None
        m = re.search(r"^\s*(Locator|Device Locator|Bank Locator):\s*([^\n]+)", block, flags=re.M)
        if m:
            slot = m.group(2).strip()
        # Size
        m = re.search(r"^\s*Size:\s*([^\n]+)", block, flags=re.M)
        size_gb = _parse_size_gb_value(m.group(1).strip()) if m else None
        # Type
        m = re.search(r"^\s*Type:\s*([^\n]+)", block, flags=re.M)
        mem_type = None
        if m:
            t = m.group(1).strip()
            mm = re.search(r"(LPDDR\d|DDR\d)", t, flags=re.I)
            mem_type = (mm.group(1).upper() if mm else t) if t and t.lower() not in ('unknown', 'other') else None
        # Speed
        m = re.search(r"^\s*Configured Memory Speed:\s*([^\n]+)", block, flags=re.M)
        if not m:
            m = re.search(r"^\s*Speed:\s*([^\n]+)", block, flags=re.M)
        speed_mt_s = _parse_speed_value(m.group(1).strip()) if m else None

        # Include even empty slots (size_gb = 0.0) to visualize usage
        if slot or size_gb is not None or speed_mt_s is not None:
            slots.append({
                'slot': slot or f"Slot {len(slots)+1}",
                'size_gb': size_gb if size_gb is not None else 0.0,
                'speed_mt_s': speed_mt_s,
                'type': mem_type,
            })
    return slots


def _parse_lshw(text: str) -> tuple[str | None, int | None]:
    types: list[str] = []
    speeds: list[int] = []
    for line in text.splitlines():
        s = line.strip()
        if s.lower().startswith('description:'):
            val = s.split(':', 1)[1].strip()
            m = re.search(r"(LPDDR\d|DDR\d)", val, flags=re.I)
            if m:
                types.append(m.group(1).upper())
        elif s.lower().startswith('clock:'):
            val = s.split(':', 1)[1].strip()
            spd = _parse_speed_value(val)
            if spd:
                speeds.append(spd)
    return _summarize_types(types), _summarize_speed(speeds)


def _parse_lshw_slots(text: str) -> list[dict[str, object]]:
    """Best-effort per-slot parsing from lshw output."""
    slots: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('*-bank') or s.lower().startswith('bank:') or s.lower().startswith('slot:'):
            if current:
                # finalize
                if 'slot' not in current:
                    current['slot'] = f"Slot {len(slots)+1}"
                if 'size_gb' not in current:
                    current['size_gb'] = 0.0
                slots.append(current)
            current = {}
            # Name
            name = s.split(':', 1)[-1].strip() if ':' in s else s
            if name:
                current['slot'] = name
        elif s.lower().startswith('description:') and current is not None and 'slot' not in current:
            current['slot'] = s.split(':', 1)[1].strip()
        elif s.lower().startswith('size:') and current is not None:
            size_gb = _parse_size_gb_value(s.split(':', 1)[1].strip())
            if size_gb is not None:
                current['size_gb'] = size_gb
        elif s.lower().startswith('clock:') and current is not None:
            speed_mt_s = _parse_speed_value(s.split(':', 1)[1].strip())
            if speed_mt_s is not None:
                current['speed_mt_s'] = speed_mt_s
    if current:
        if 'slot' not in current:
            current['slot'] = f"Slot {len(slots)+1}"
        if 'size_gb' not in current:
            current['size_gb'] = 0.0
        slots.append(current)
    # Normalize defaults
    for i, sl in enumerate(slots):
        sl.setdefault('slot', f"Slot {i+1}")
        sl.setdefault('size_gb', 0.0)
        sl.setdefault('speed_mt_s', None)
        sl.setdefault('type', None)
    return slots


def linux_get_ram_type_speed() -> tuple[str | None, int | None]:
    # Try dmidecode
    if shutil.which('dmidecode'):
        rc, out, err = _run(['dmidecode', '-t', 'memory'])
        if rc != 0 and any(x in err for x in ['Permission denied', 'You must be root', 'Operation not permitted']):
            # Non-interactive sudo attempt
            rc, out, err = _run(['sudo', '-n', 'dmidecode', '-t', 'memory'])
        if rc == 0 and out.strip():
            t, s = _parse_dmidecode(out)
            if t or s:
                return t, s

    # Try lshw
    if shutil.which('lshw'):
        rc, out, err = _run(['lshw', '-C', 'memory'])
        if rc == 0 and out.strip():
            t, s = _parse_lshw(out)
            if t or s:
                return t, s

    return None, None


def linux_get_ram_slots() -> list[dict[str, object]]:
    # Prefer dmidecode for detailed slots
    if shutil.which('dmidecode'):
        rc, out, err = _run(['dmidecode', '-t', 'memory'])
        if rc != 0 and any(x in err for x in ['Permission denied', 'You must be root', 'Operation not permitted']):
            rc, out, err = _run(['sudo', '-n', 'dmidecode', '-t', 'memory'])
        if rc == 0 and out.strip():
            slots = _parse_dmidecode_slots(out)
            if slots:
                return slots
    # Fallback to lshw if available
    if shutil.which('lshw'):
        # -class memory gives bank details more often
        rc, out, err = _run(['lshw', '-class', 'memory'])
        if rc == 0 and out.strip():
            slots = _parse_lshw_slots(out)
            if slots:
                return slots
    return []


# ---------------- Windows ----------------

def _code_to_ddr_type(code) -> str | None:
    try:
        c = int(code)
    except Exception:
        return None
    mapping = {
        20: 'DDR',
        21: 'DDR2',
        22: 'DDR2 FB-DIMM',
        24: 'DDR3',
        26: 'DDR4',
        27: 'LPDDR',
        29: 'LPDDR3',
        30: 'LPDDR4',
        34: 'DDR5',
        35: 'LPDDR5',
    }
    return mapping.get(c)


def windows_get_ram_type_speed() -> tuple[str | None, int | None]:
    ps = shutil.which('powershell') or shutil.which('pwsh')
    if not ps:
        return None, None
    script = (
        "(Get-CimInstance Win32_PhysicalMemory | "
        " Select-Object SMBIOSMemoryType, MemoryType, Speed, ConfiguredClockSpeed | ConvertTo-Json)"
    )
    rc, out, err = _run([ps, '-NoProfile', '-Command', script])
    if rc != 0 or not out.strip():
        return None, None
    try:
        import json  # Local import to avoid dependency when unused
        data = json.loads(out)
        if isinstance(data, dict):
            data = [data]
        types: list[str] = []
        speeds: list[int] = []
        for d in data:
            t = _code_to_ddr_type(d.get('SMBIOSMemoryType') or d.get('MemoryType'))
            if t:
                types.append(t)
            sp = d.get('ConfiguredClockSpeed') or d.get('Speed')
            if sp is not None:
                try:
                    speeds.append(int(sp))
                except Exception:
                    val = _parse_speed_value(str(sp))
                    if val:
                        speeds.append(val)
        return _summarize_types(types), _summarize_speed(speeds)
    except Exception:
        return None, None


def windows_get_ram_slots() -> list[dict[str, object]]:
    ps = shutil.which('powershell') or shutil.which('pwsh')
    if not ps:
        return []
    script = (
        "(Get-CimInstance Win32_PhysicalMemory | "
        " Select-Object DeviceLocator, BankLabel, Capacity, ConfiguredClockSpeed, Speed | ConvertTo-Json)"
    )
    rc, out, err = _run([ps, '-NoProfile', '-Command', script])
    if rc != 0 or not out.strip():
        return []
    try:
        data = json.loads(out)
        if isinstance(data, dict):
            data = [data]
        slots: list[dict[str, object]] = []
        for d in data:
            slot = d.get('DeviceLocator') or d.get('BankLabel') or f"Slot {len(slots)+1}"
            cap = d.get('Capacity')
            size_gb = None
            if cap is not None:
                try:
                    size_gb = _bytes_to_gb(int(cap))
                except Exception:
                    size_gb = None
            sp = d.get('ConfiguredClockSpeed') or d.get('Speed')
            speed_mt_s = None
            if sp is not None:
                try:
                    speed_mt_s = int(sp)
                except Exception:
                    speed_mt_s = _parse_speed_value(str(sp))
            slots.append({
                'slot': str(slot),
                'size_gb': size_gb if size_gb is not None else 0.0,
                'speed_mt_s': speed_mt_s,
                'type': None,
            })
        return slots
    except Exception:
        return []


# ---------------- macOS ----------------

def _parse_system_profiler_text(text: str) -> tuple[str | None, int | None]:
    types: list[str] = []
    speeds: list[int] = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('Type:'):
            val = s.split(':', 1)[1].strip()
            m = re.search(r"(LPDDR\d|DDR\d)", val, flags=re.I)
            types.append(m.group(1).upper() if m else val)
        elif s.startswith('Speed:'):
            val = s.split(':', 1)[1].strip()
            spd = _parse_speed_value(val)
            if spd:
                speeds.append(spd)
    return _summarize_types(types), _summarize_speed(speeds)


def mac_get_ram_type_speed() -> tuple[str | None, int | None]:
    sp = shutil.which('system_profiler')
    if not sp:
        return None, None

    # Try JSON for structured parsing
    rc, out, err = _run([sp, 'SPMemoryDataType', '-json'])
    if rc == 0 and out.strip():
        try:
            import json
            data = json.loads(out)
            arr = data.get('SPMemoryDataType') or []
            types: list[str] = []
            speeds: list[int] = []
            for dimm in arr:
                t = dimm.get('dimm_type')
                if t:
                    m = re.search(r"(LPDDR\d|DDR\d)", t, flags=re.I)
                    types.append(m.group(1).upper() if m else t)
                s = dimm.get('dimm_speed')
                if s:
                    val = _parse_speed_value(str(s))
                    if val:
                        speeds.append(val)
            return _summarize_types(types), _summarize_speed(speeds)
        except Exception:
            pass

    # Fallback to text parsing
    rc, out, err = _run([sp, 'SPMemoryDataType'])
    if rc == 0 and out.strip():
        return _parse_system_profiler_text(out)

    return None, None


def mac_get_ram_slots() -> list[dict[str, object]]:
    sp = shutil.which('system_profiler')
    if not sp:
        return []
    rc, out, err = _run([sp, 'SPMemoryDataType', '-json'])
    if rc != 0 or not out.strip():
        # Fallback to text parsing
        rc2, out2, err2 = _run([sp, 'SPMemoryDataType'])
        if rc2 != 0 or not out2.strip():
            return []
        # Minimal text fallback
        slots: list[dict[str, object]] = []
        current: dict[str, object] | None = None
        for line in out2.splitlines():
            s = line.strip()
            if s.lower().startswith('bank:') or s.lower().startswith('slot:'):
                if current:
                    slots.append(current)
                current = {'slot': s.split(':', 1)[1].strip()}
            elif s.lower().startswith('size:') and current is not None:
                current['size_gb'] = _parse_size_gb_value(s.split(':', 1)[1].strip()) or 0.0
            elif s.lower().startswith('speed:') and current is not None:
                current['speed_mt_s'] = _parse_speed_value(s.split(':', 1)[1].strip())
        if current:
            slots.append(current)
        for i, sl in enumerate(slots):
            sl.setdefault('slot', f"Slot {i+1}")
            sl.setdefault('size_gb', 0.0)
            sl.setdefault('speed_mt_s', None)
            sl.setdefault('type', None)
        return slots
    try:
        data = json.loads(out)
        arr = data.get('SPMemoryDataType') or []
        slots: list[dict[str, object]] = []
        for dimm in arr:
            slot = dimm.get('dimm_slot') or dimm.get('_name') or f"Slot {len(slots)+1}"
            size = dimm.get('dimm_size')
            speed = dimm.get('dimm_speed')
            mem_type = dimm.get('dimm_type')
            slots.append({
                'slot': str(slot),
                'size_gb': _parse_size_gb_value(str(size)) or 0.0,
                'speed_mt_s': _parse_speed_value(str(speed)),
                'type': (re.search(r"(LPDDR\d|DDR\d)", str(mem_type), flags=re.I).group(1).upper()
                         if mem_type and re.search(r"(LPDDR\d|DDR\d)", str(mem_type), flags=re.I) else mem_type),
            })
        return slots
    except Exception:
        return []


def get_ram_slots() -> list[dict[str, object]]:
    osname = platform.system()
    try:
        if osname == 'Linux':
            return linux_get_ram_slots()
        if osname == 'Windows':
            return windows_get_ram_slots()
        if osname == 'Darwin':
            return mac_get_ram_slots()
    except Exception:
        pass
    return []


def plot_ram_slots(slots: list[dict[str, object]], save_path: str | None = None, show: bool = False) -> str | None:
    """
    Create a simple bar chart comparing slot sizes and speeds.
    Returns the saved path if saved.
    """
    if not slots:
        return None
    try:
        # Select a non-interactive backend unless the user asked to show the chart
        import matplotlib
        if not show:
            try:
                matplotlib.use("Agg", force=True)
            except Exception:
                pass
        import matplotlib.pyplot as plt  # Local import to avoid hard dependency unless used
    except Exception:
        print("matplotlib is not installed. Install it or run: pip install matplotlib")
        return None

    # Prepare data
    names = [str(s.get('slot') or f"Slot {i+1}") for i, s in enumerate(slots)]
    sizes = [float(s.get('size_gb') or 0.0) for s in slots]
    speeds = [float(s.get('speed_mt_s') or 0.0) if s.get('speed_mt_s') is not None else 0.0 for s in slots]

    width = max(6, len(names) * 1.2)
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(width, 6), sharex=True)

    ax1.bar(names, sizes, color='skyblue')
    ax1.set_ylabel('Size (GB)')
    ax1.set_title('RAM Slots: Size per Slot')

    ax2.bar(names, speeds, color='salmon')
    ax2.set_ylabel('Speed (MT/s)')
    ax2.set_title('RAM Slots: Speed per Slot')

    for ax in (ax1, ax2):
        ax.grid(axis='y', linestyle='--', alpha=0.4)

    plt.xticks(rotation=45, ha='right')
    plt.tight_layout()

    saved = None
    if save_path:
        fig.savefig(save_path, dpi=160, bbox_inches='tight')
        saved = save_path
    if show:
        plt.show()
    plt.close(fig)
    return saved


def get_ram_info() -> dict[str, object]:
    """Return a structured dictionary of RAM info suitable for JSON logging."""
    total_gb = get_total_ram_gb()
    osname = platform.system()

    mem_type: str | None = None
    speed_mt_s: int | None = None

    try:
        if osname == 'Linux':
            mem_type, speed_mt_s = linux_get_ram_type_speed()
        elif osname == 'Windows':
            mem_type, speed_mt_s = windows_get_ram_type_speed()
        elif osname == 'Darwin':
            mem_type, speed_mt_s = mac_get_ram_type_speed()
    except Exception:
        # Avoid failing the whole script if one method errors
        pass

    snapshot = get_ram_usage_snapshot()

    return {
        "os": osname,
        "total_gb": total_gb,
        "type": mem_type,
        "speed_mt_s": speed_mt_s,
        "usage": snapshot,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="RAM Info utility")
    parser.add_argument("--json", action="store_true", help="Print structured JSON to stdout")
    parser.add_argument("--plot-ram-slots", action="store_true", help="Generate a bar chart comparing RAM slot size and speed")
    parser.add_argument("--save-chart", metavar="PATH", default="ram_slots.png", help="Path to save the chart (used with --plot-ram-slots)")
    parser.add_argument("--show-chart", action="store_true", help="Display the chart window (may require a GUI)")
    args = parser.parse_args()

    if args.json:
        print(json.dumps(get_ram_info(), ensure_ascii=False))
        return

    info = get_ram_info()
    print(f"Total RAM (GB): {info['total_gb'] if info['total_gb'] is not None else 'Unknown'}")
    print(f"Type: {info['type'] if info['type'] else 'Unknown'}")
    print(f"Speed: {str(info['speed_mt_s']) + ' MT/s' if info['speed_mt_s'] else 'Unknown'}")

    # Real-time RAM usage snapshot
    snapshot = info.get('usage')
    if isinstance(snapshot, dict):
        print(
            f"Usage (real-time): total={snapshot['total_gb']} GB, "
            f"used={snapshot['used_gb']} GB, free={snapshot['free_gb']} GB, "
            f"percent={snapshot['percent']}%"
        )
    else:
        print("Usage (real-time): Unknown (psutil not installed)")

    # Optional plotting of RAM slots
    if args.plot_ram_slots:
        slots = get_ram_slots()
        if not slots:
            print("No per-slot memory information available on this system.")
            return
        saved_path = plot_ram_slots(slots, save_path=args.save_chart, show=args.show_chart)
        if saved_path:
            print(f"Saved chart to: {saved_path}")


if __name__ == '__main__':
    main()

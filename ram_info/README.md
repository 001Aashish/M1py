# RAM Info Script

Prints total installed RAM (GB), memory type, speed, and a real-time usage snapshot.

## Quick start

- Create a virtualenv (optional) and install deps:
  
  ```bash
  python3 -m venv .venv && source .venv/bin/activate
  pip install -r requirements.txt
  ```

- Run:
  
  ```bash
  python3 ram_info.py
  ```

- JSON output for easy parsing/logging:
  
  ```bash
  python3 ram_info.py --json
  ```

- Plot RAM slot usage (requires `matplotlib`):
  
  ```bash
  # Save a chart to ram_slots.png
  python3 ram_info.py --plot-ram-slots --save-chart ram_slots.png

  # Optionally show an interactive window (if GUI available)
  python3 ram_info.py --plot-ram-slots --show-chart
  ```

## How it works

- Total/Usage: via `psutil.virtual_memory()`.
- Type/Speed (best-effort):
  - Linux: Tries `dmidecode -t memory` (may require root), then `lshw -C memory`.
  - Windows: Uses PowerShell `Get-CimInstance Win32_PhysicalMemory`.
  - macOS: Uses `system_profiler SPMemoryDataType`.

If tools/permissions are missing, Type/Speed may print `Unknown`.

## Tips (Linux)

- Install helpers: `sudo apt-get install dmidecode lshw` (or your distro equivalent).
- For most accurate results, run with privileges: `sudo python3 ram_info.py` (optional).

## JSON schema

The `--json` output is a single object:

```json
{
  "os": "Linux | Windows | Darwin",
  "total_gb": 15.45,
  "type": "DDR4 | LPDDR5 | null",
  "speed_mt_s": 3200,
  "usage": {
    "total_gb": 15.45,
    "used_gb": 3.21,
    "free_gb": 11.12,
    "percent": 20.7
  }
}
```

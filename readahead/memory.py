"""How much memory this process and the system use, for the log. Read from /proc (Linux).

earlyoom kills the largest process when the system's free memory and swap run low. These
numbers show how large readahead is, and how close the system is to that point.
"""


def _field(path: str, name: str) -> int:
    """A "Name:  1234 kB" line of a /proc file, in MiB. 0 when the line is missing."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith(name + ":"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0


def line() -> str:
    """This process now and at its peak, and what the system has left."""
    rss = _field("/proc/self/status", "VmRSS")
    peak = _field("/proc/self/status", "VmHWM")
    available = _field("/proc/meminfo", "MemAvailable")
    swap_free = _field("/proc/meminfo", "SwapFree")
    return f"rss {rss} MiB, peak {peak} MiB; system: {available} MiB available, {swap_free} MiB swap free"

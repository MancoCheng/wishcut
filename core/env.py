#!/usr/bin/env python3
"""
跨平台运行环境探测、安全并发计算、硬件编解码路由、抠像后端检测与字体解析。
用法：python3 core/env.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

try:
    from PIL import ImageFont
except ImportError:
    ImageFont = None

REPO_ROOT = Path(__file__).resolve().parent.parent
FONT_DIR = REPO_ROOT / "assets" / "fonts"
PRESET_DIR = REPO_ROOT / "presets"


def find_tool(name: str) -> str:
    p = shutil.which(name)
    if p:
        return p
    if platform.system() != "Windows":
        extra_dirs = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
    else:
        extra_dirs = [
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links"),
            os.path.expandvars(r"%USERPROFILE%\scoop\shims"),
            r"C:\ProgramData\chocolatey\bin",
            r"C:\ffmpeg\bin",
        ]
        # Also probe WinGet FFmpeg package subdirectories in case Links is not yet in PATH
        winget_pkgs = Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"))
        if winget_pkgs.exists():
            for pkg in winget_pkgs.glob("Gyan.FFmpeg*"):
                for sub in pkg.glob("**/bin"):
                    extra_dirs.append(str(sub))
    for d in extra_dirs:
        cand = Path(d) / (name + (".exe" if platform.system() == "Windows" else ""))
        if cand.exists():
            return str(cand)
    raise RuntimeError(f"找不到必需命令行工具 `{name}`，请先安装并加入 PATH。")


def has_module(mod_name: str) -> bool:
    return importlib.util.find_spec(mod_name) is not None


@lru_cache(maxsize=1)
def ffmpeg_capabilities() -> dict:
    ff = find_tool("ffmpeg")
    hw = subprocess.run([ff, "-hide_banner", "-hwaccels"], capture_output=True, text=True).stdout
    enc = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    sys_name = platform.system()

    hwaccel = None
    if sys_name == "Darwin" and "videotoolbox" in hw:
        hwaccel = "videotoolbox"
    elif "cuda" in hw:
        hwaccel = "cuda"

    v_encoder = "libx264"
    if sys_name == "Darwin" and "h264_videotoolbox" in enc:
        v_encoder = "h264_videotoolbox"
    elif "h264_nvenc" in enc:
        v_encoder = "h264_nvenc"

    a_encoder = "aac_at" if (sys_name == "Darwin" and "aac_at" in enc) else "aac"
    return {"hwaccel": hwaccel, "fast_v_encoder": v_encoder, "a_encoder": a_encoder}


def total_ram_gb() -> float:
    sys_name = platform.system()
    try:
        if sys_name == "Darwin":
            b = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
            return b / (1024 ** 3)
        if sys_name == "Linux":
            with open("/proc/meminfo", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) / (1024 ** 2)
        if sys_name == "Windows":
            import ctypes
            class MEMSTAT(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            stat = MEMSTAT()
            stat.dwLength = ctypes.sizeof(stat)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return stat.ullTotalPhys / (1024 ** 3)
    except Exception:
        pass
    return 16.0


def recommended_workers(requested: int = 0) -> int:
    """按 CPU 核数和内存容量自动推算安全并行进程数，防止 8G/16G 机器爆内存。"""
    if requested and requested > 0:
        return requested
    cpus = os.cpu_count() or 4
    ram = total_ram_gb()
    by_cpu = max(1, cpus - 2) if cpus > 4 else max(1, cpus - 1)
    by_ram = max(1, int(ram // 2.5))
    return max(1, min(by_cpu, by_ram, 12))


def probe_media(path: str | Path) -> dict:
    ffp = find_tool("ffprobe")
    out = subprocess.check_output(
        [ffp, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        text=True,
    )
    info = json.loads(out)
    v_stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    w = h = 0
    fps = 30.0
    if v_stream:
        w, h = int(v_stream["width"]), int(v_stream["height"])
        rot = 0
        for sd in v_stream.get("side_data_list", []):
            if "rotation" in sd:
                rot = abs(int(sd["rotation"]))
        if rot in (90, 270):
            w, h = h, w
        r_str = v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "30/1"
        if "/" in r_str:
            num, den = r_str.split("/")
            fps = float(num) / float(den) if float(den) else 30.0
        else:
            fps = float(r_str)
    return {
        "path": str(Path(path).resolve()),
        "duration": float(info.get("format", {}).get("duration", 0.0)),
        "width": w,
        "height": h,
        "fps": round(fps, 3),
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
        "audio_sample_rate": int(a_stream["sample_rate"]) if a_stream and "sample_rate" in a_stream else None,
        "orientation": "portrait" if h >= w else "landscape",
    }


def resolve_font_path(spec: str) -> tuple[str, str]:
    """跨平台解析字体路径，支持 `字体名.otf` / 绝对路径 / `可变字体.ttf#Bold`。"""
    name, _, variant = spec.partition("#")
    p = Path(name).expanduser()
    if p.is_absolute() and p.exists():
        return str(p), variant

    search_dirs = [FONT_DIR]
    sys_name = platform.system()
    if sys_name == "Darwin":
        search_dirs += [Path.home() / "Library/Fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts")]
    elif sys_name == "Windows":
        search_dirs += [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
                        Path.home() / "AppData/Local/Microsoft/Windows/Fonts"]
    else:
        search_dirs += [Path("/usr/share/fonts"), Path.home() / ".local/share/fonts", Path.home() / ".fonts"]

    for d in search_dirs:
        cand = d / name
        if cand.exists():
            return str(cand), variant

    raise FileNotFoundError(
        f"找不到字体 `{name}`。请放入 `{FONT_DIR}` 或在预设中提供绝对路径。"
    )


@lru_cache(maxsize=256)
def load_font(spec: str, size: int) -> ImageFont.FreeTypeFont:
    size = max(1, int(size))
    path, variant = resolve_font_path(spec)
    f = ImageFont.truetype(path, size)
    if variant:
        try:
            f.set_variation_by_name(variant.encode())
        except Exception:
            pass
    return f


def load_preset(name_or_path: str | Path) -> dict:
    p = Path(name_or_path)
    if not p.exists():
        p = PRESET_DIR / (f"{name_or_path}.json" if not str(name_or_path).endswith(".json") else str(name_or_path))
    if not p.exists():
        raise FileNotFoundError(f"找不到预设文件：{name_or_path}")
    return json.loads(p.read_text(encoding="utf-8"))


def cutout_backend() -> str:
    if platform.system() == "Darwin" and shutil.which("swiftc"):
        try:
            if int(platform.mac_ver()[0].split(".")[0]) >= 14:
                return "apple_vision"
        except Exception:
            pass
    if has_module("rembg") and has_module("onnxruntime") and has_module("PIL"):
        return "rembg"
    return "none"


def check_env_report() -> dict:
    ok_ff = ok_ffp = True
    try:
        ff = find_tool("ffmpeg")
    except Exception as e:
        ff, ok_ff = str(e), False
    try:
        ffp = find_tool("ffprobe")
    except Exception as e:
        ffp, ok_ffp = str(e), False

    asr_engines = []
    if platform.system() == "Darwin" and platform.machine() == "arm64" and has_module("mlx_whisper"):
        asr_engines.append("mlx-whisper")
    if has_module("sherpa_onnx"):
        asr_engines.append("sensevoice-onnx")
    if has_module("faster_whisper"):
        asr_engines.append("faster-whisper")
    if shutil.which("whisper-cli"):
        asr_engines.append("whisper.cpp")

    return {
        "os": f"{platform.system()} {platform.machine()}",
        "python": platform.python_version(),
        "cpu_cores": os.cpu_count() or 1,
        "ram_gb": round(total_ram_gb(), 1),
        "recommended_workers": recommended_workers(),
        "required": {
            "ffmpeg": ok_ff,
            "ffprobe": ok_ffp,
            "numpy": has_module("numpy"),
            "Pillow": has_module("PIL"),
            "scipy": has_module("scipy"),
        },
        "optional": {
            "mediapipe_hair_mask": has_module("mediapipe"),
            "offline_asr_engines": asr_engines,
            "cutout_backend": cutout_backend(),
        },
        "ffmpeg_caps": ffmpeg_capabilities() if ok_ff else {},
        "bundled_fonts": sorted(p.name for p in FONT_DIR.glob("*") if p.suffix.lower() in (".otf", ".ttf")),
    }


if __name__ == "__main__":
    rep = check_env_report()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    all_ok = all(rep["required"].values())
    print("\n状态：" + ("必需项齐全，可以开始！" if all_ok else "缺少必需依赖，请先按 README 安装。"))
    sys.exit(0 if all_ok else 1)

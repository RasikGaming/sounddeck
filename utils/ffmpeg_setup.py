"""
FFmpeg & Deno JS Runtime Setup Utility - Multi-Architecture Provisioner

Supports both:
  - ARM64 / aarch64 (Oracle Cloud Ampere A1)
  - x86_64 / amd64 (AMD Ryzen / Intel)

1. Checks system PATH for 'ffmpeg'. If missing, auto-downloads the matching
   static binary for the host CPU architecture into ./bin.
2. Ensures 'deno' is available in ./bin and in PATH for yt-dlp 2026 EJS solving.
"""

import os
import sys
import shutil
import zipfile
import tarfile
import tempfile
import platform
import urllib.request

BIN_DIR = os.path.join(os.getcwd(), "bin")
FFMPEG_BINARY_NAME = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
DENO_BINARY_NAME = "deno.exe" if os.name == "nt" else "deno"


def _get_arch() -> str:
    """Return normalized architecture: 'arm64', 'x86_64', or 'unknown'."""
    m = platform.machine().lower()
    if m in ("aarch64", "arm64"):
        return "arm64"
    if m in ("x86_64", "amd64", "x64"):
        return "x86_64"
    return "unknown"


def _ensure_bin_in_path():
    os.makedirs(BIN_DIR, exist_ok=True)
    current_path = os.environ.get("PATH", "")
    if BIN_DIR not in current_path.split(os.pathsep):
        os.environ["PATH"] = f"{BIN_DIR}{os.pathsep}{current_path}"


def ensure_deno_runtime() -> str | None:
    """Ensure Deno v2+ JS runtime matching host architecture is in PATH."""
    _ensure_bin_in_path()
    deno_path = shutil.which("deno")
    if deno_path:
        return deno_path

    local_deno = os.path.join(BIN_DIR, DENO_BINARY_NAME)
    if os.path.isfile(local_deno):
        if os.name != "nt":
            os.chmod(local_deno, 0o755)
        try:
            import subprocess
            res = subprocess.run([local_deno, "--version"], capture_output=True, timeout=3)
            if res.returncode == 0:
                return local_deno
        except Exception:
            pass
        # Wrong-architecture binary (e.g. x86_64 copied to ARM64) -> remove and re-download!
        try:
            os.remove(local_deno)
        except OSError:
            pass

    if platform.system() != "Linux":
        return None

    arch = _get_arch()
    if arch == "arm64":
        download_url = (
            "https://github.com/denoland/deno/releases/latest/download/"
            "deno-aarch64-unknown-linux-gnu.zip"
        )
    elif arch == "x86_64":
        download_url = (
            "https://github.com/denoland/deno/releases/latest/download/"
            "deno-x86_64-unknown-linux-gnu.zip"
        )
    else:
        return None

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".zip")
    os.close(tmp_fd)
    try:
        print(f"[startup] Downloading static Deno JS runtime ({arch})...", flush=True)
        urllib.request.urlretrieve(download_url, tmp_path)
        with zipfile.ZipFile(tmp_path, "r") as zf:
            zf.extractall(BIN_DIR)
        if os.path.isfile(local_deno):
            os.chmod(local_deno, 0o755)
            print(f"[startup] Deno JS runtime ready: {local_deno}", flush=True)
            return local_deno
    except Exception as exc:
        print(f"[startup] Deno download warning: {exc}", file=sys.stderr, flush=True)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return None


def get_ffmpeg_executable() -> str:
    """Return path to working FFmpeg binary matching host CPU architecture."""
    _ensure_bin_in_path()
    ensure_deno_runtime()

    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        return ffmpeg_path

    local_ffmpeg = os.path.join(BIN_DIR, FFMPEG_BINARY_NAME)
    if os.path.isfile(local_ffmpeg):
        if os.name == "nt" or os.access(local_ffmpeg, os.X_OK):
            return local_ffmpeg

    downloaded_path = download_static_ffmpeg()
    if downloaded_path:
        return downloaded_path

    raise RuntimeError(
        f"FFmpeg binary not found on {platform.system()} ({platform.machine()}). "
        "Run 'sudo apt install -y ffmpeg' to install system packages."
    )


def download_static_ffmpeg() -> str | None:
    if platform.system() != "Linux":
        return None

    arch = _get_arch()
    if arch == "arm64":
        release_url = "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz"
    elif arch == "x86_64":
        release_url = "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"
    else:
        return None

    os.makedirs(BIN_DIR, exist_ok=True)
    local_ffmpeg = os.path.join(BIN_DIR, "ffmpeg")
    if os.path.isfile(local_ffmpeg):
        os.chmod(local_ffmpeg, 0o755)
        return local_ffmpeg

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".tar.xz")
    os.close(tmp_fd)
    try:
        print(f"[ffmpeg_setup] Downloading static FFmpeg binary ({arch})...", flush=True)
        urllib.request.urlretrieve(release_url, tmp_path)
        with tarfile.open(tmp_path, "r:xv") as tar:
            for member in tar.getmembers():
                if member.isfile() and os.path.basename(member.name) == "ffmpeg":
                    member.name = "ffmpeg"
                    tar.extract(member, BIN_DIR)
                    break
        if os.path.isfile(local_ffmpeg):
            os.chmod(local_ffmpeg, 0o755)
            print(f"[ffmpeg_setup] FFmpeg installed to {local_ffmpeg}", flush=True)
            return local_ffmpeg
        return None
    except Exception as exc:
        print(f"[ffmpeg_setup] Download/extract failed: {exc}", file=sys.stderr)
        return None
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
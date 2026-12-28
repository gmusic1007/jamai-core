"""Identity and cache location of the verified Beat This! checkpoint."""
import os
from pathlib import Path

MODEL = "final0"
MODEL_URL = "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt"
MODEL_SHA256 = "8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331"


def checkpoint_path():
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    torch_home = Path(os.environ.get("TORCH_HOME") or cache / "torch").expanduser()
    return torch_home / "hub" / "checkpoints" / f"beat_this-{MODEL}.ckpt"

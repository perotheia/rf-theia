"""Mender adapter — simulate an on-device Mender artifact install, minus Mender.

The production OTA loop is: the Mender server pushes a .mender artifact → the
theia-release / theia-swp update module stages it at $THEIA_ROOT/releases/<ver>
and flips `current` → the ArtifactInstall_Leave STATE SCRIPT hands the landed
release to the on-device UCM agent (`theia-migrate adopt` → UcmDaemon.
RequestUpdate) → UCM runs the AUTOSAR lifecycle (supervised restart → PHM-verify
→ ACTIVE or ROLLBACK). A non-zero state-script exit fails the install → Mender
ArtifactRollback restores the previous symlink.

rf-theia has no Mender server, and doesn't need one to exercise the ON-DEVICE
chain. This adapter reproduces exactly what Mender's update module does to the
disk + which state-script it fires, so a scenario can assert the whole hand-off
(stage → flip → adopt → UCM verdict → rollback) against a live rig. It is the
same surface the deleted python ucm-adopt.py driver's tests exercised, promoted
to a reusable adapter.

What it does NOT do: build a real .mender (mender-artifact) or talk to a Mender
server. The artifact FORMAT is the contract; this drives the on-device side.

Keyword-friendly surface (methods raise AssertionError on a real failure so
Robot reports a test FAIL, not a library error):
  - stage_release(version, bin_src=None)   lay down releases/<ver>/ + flip current
  - deliver(version)                       flip current + run ArtifactInstall_Leave
                                           (returns the adopt exit code)
  - rollback()                             restore `current` → the previous release
  - current_version()                      what `current` points at
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional


class MenderAdapter:
    """Drives the on-device Mender install chain against a THEIA_ROOT tree.

    theia_root: the install prefix the rig runs from (…/install/<machine> in a
    dev workspace, /opt/theia on a deb rig). The state-scripts + theia-migrate
    resolve everything relative to it.
    """

    def __init__(self, theia_root: str, repo_root: Optional[str] = None) -> None:
        self.root = Path(theia_root).resolve()
        # The ArtifactInstall_Leave state-script ships in the framework tree; a
        # dev rig runs it from the source checkout, a deb rig from /opt/theia.
        rr = Path(repo_root) if repo_root else Path(
            os.environ.get("THEIA_ROOT", "")) or self.root
        self._state_script = (
            Path(rr) / "platform" / "runtime" / "ota" / "state-scripts"
            / "ArtifactInstall_Leave_01_ucm-request")
        self._prev: Optional[str] = None
        # Snapshot the base bin dir ONCE at init (whatever `current` points at
        # now — the real, runnable binaries). A free-swap stage reuses THIS, not
        # a re-resolved `current`, so a chain of deliveries can't lose the bins
        # by pointing current at a binless staged release.
        self._base_bin: Optional[Path] = self._current_bin()

    # ── stage / deliver ─────────────────────────────────────────────────────
    def stage_release(self, version: str,
                      bin_src: Optional[str] = None) -> str:
        """Lay down releases/<version>/ the way the theia-swp module unpacks a
        .mender. Copies bin/ from bin_src (default: the current release's bin/,
        i.e. a free-swap to the same binaries) so the staged release is runnable.
        Does NOT flip `current` — deliver() does that, mirroring the module's
        stage-then-switch order."""
        rel = self.root / "releases" / version
        rel.mkdir(parents=True, exist_ok=True)
        src = Path(bin_src) if bin_src else self._base_bin
        if src and src.is_dir():
            dst = rel / "bin"
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
        (rel / "version.txt").write_text(version + "\n")
        return str(rel)

    def deliver(self, version: str) -> int:
        """Flip `current` → releases/<version> (recording the previous for
        rollback), then run the ArtifactInstall_Leave state-script exactly as
        Mender does. Returns the state-script exit code: 0 = install accepted
        (UCM adopted, or symlink-only on a rig with no UCM); non-zero = an
        explicit UCM reject → in production Mender ArtifactRollback fires."""
        rel = self.root / "releases" / version
        if not rel.is_dir():
            raise AssertionError(
                f"deliver: release {version} not staged at {rel}; "
                f"call Stage Release first")
        self._flip_current(f"releases/{version}")
        if not self._state_script.is_file():
            raise AssertionError(
                f"deliver: state-script not found at {self._state_script}")
        env = dict(os.environ, THEIA_ROOT=str(self.root))
        proc = subprocess.run(
            ["sh", str(self._state_script)], env=env,
            capture_output=True, text=True, timeout=60)
        # Surface the hand-off output for the Robot log regardless of outcome.
        out = (proc.stdout + proc.stderr).strip()
        if out:
            print(f"[mender.deliver {version}]\n{out}")
        return proc.returncode

    def rollback(self) -> str:
        """Restore `current` → the release it pointed at before the last
        deliver() — Mender's ArtifactRollback. Raises if there is no previous."""
        if not self._prev:
            raise AssertionError("rollback: no previous release recorded")
        self._flip_current(self._prev)
        restored, self._prev = self._prev, None
        return restored

    # ── introspection ───────────────────────────────────────────────────────
    def current_version(self) -> str:
        cur = self.root / "current"
        if not cur.is_symlink():
            return ""
        return os.readlink(cur).replace("releases/", "")

    # ── internals ───────────────────────────────────────────────────────────
    def _current_bin(self) -> Optional[Path]:
        cur = self.root / "current"
        if cur.exists():
            b = cur / "bin"
            if b.is_dir():
                return b
        return None

    def _flip_current(self, target_rel: str) -> None:
        """Atomically re-aim `current` → <target_rel> (relative to root), the way
        the update module does. Records the prior target for rollback()."""
        cur = self.root / "current"
        if cur.is_symlink():
            self._prev = os.readlink(cur)
        tmp = self.root / ".current.tmp"
        if tmp.exists() or tmp.is_symlink():
            tmp.unlink()
        os.symlink(target_rel, tmp)
        os.replace(tmp, cur)   # atomic swap

"""One interface, three backends: SIM / REPLAY / LIVE. The cycle above doesn't care which one
it's talking to - same brain either way, only the telemetry source changes."""
from __future__ import annotations
from abc import ABC, abstractmethod

from eon.models import ClusterTopology, GpuFrame, Action, ActionResult


class TelemetryAdapter(ABC):
    """Every adapter does three things: discover the cluster, poll frames, enact actions.

    `mode` (SIM/REPLAY/LIVE) ends up in the UI badge so nobody mistakes sim numbers for
    real hardware.
    """

    mode: str = "SIM"

    @abstractmethod
    def discover(self) -> ClusterTopology:
        """Current nodes, GPUs and whatever jobs are pending."""

    @abstractmethod
    def poll(self) -> list[GpuFrame]:
        """Latest frame for each GPU."""

    @abstractmethod
    def enact(self, action: Action) -> ActionResult:
        """Carry out an action - cordon/drain/migrate/consolidate/annotate/etc.

        Advisory-first: only called when EON_MODE=enact and confidence is high. In SIM it
        mutates the simulated cluster, so the UI actually shows the action doing something.
        """

    # optional start/stop hooks - no-op unless an adapter needs them
    def start(self) -> None:  # pragma: no cover - trivial
        pass

    def stop(self) -> None:  # pragma: no cover - trivial
        pass

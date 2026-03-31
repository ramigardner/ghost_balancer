"""
Ghost Balancer v1.0
===================
Dynamic Identity System for Multi-Region Cloud Infrastructure.

Adaptive load balancing via exponential decay scoring and tick-based
trust recovery. No external dependencies required.

License : MIT
Author  : Ramiro
"""

import random
from math import exp
from collections import Counter


class GhostBalancerMIT:
    """
    A weighted load balancer that assigns a dynamic Ghost Score to each
    region based on its recent performance history.

    The score is computed using exponential decay weighting so that recent
    events carry more influence than older ones. Successes benefit from a
    2.5x recovery multiplier, creating an asymmetric trust curve that
    favours stability over penalisation.

    Score range: [floor, 1.0]  (default floor = 0.1)

    Parameters
    ----------
    regions : list[str]
        Names of the regions or clusters to balance across.
    decay_rate : float, optional
        Controls how quickly past events lose relevance.
        Higher values react faster to recent changes. Default is 0.2.
    recovery_multiplier : float, optional
        Weight boost applied to successful events.
        Values above 1.0 make recovery faster than degradation. Default is 2.5.
    window_size : int, optional
        Maximum number of events retained per region. Default is 30.
    score_floor : float, optional
        Minimum score a region can reach. Prevents permanent exclusion
        and preserves identity in the routing pool. Default is 0.1.
    """

    def __init__(
        self,
        regions: list,
        decay_rate: float = 0.2,
        recovery_multiplier: float = 2.5,
        window_size: int = 30,
        score_floor: float = 0.1,
    ):
        self.regions = regions
        self.decay_rate = decay_rate
        self.recovery_multiplier = recovery_multiplier
        self.window_size = window_size
        self.score_floor = score_floor

        self.registry: dict[str, list] = {r: [] for r in regions}
        self.tick: int = 0

    # ------------------------------------------------------------------
    # Core API
    # ------------------------------------------------------------------

    def record_performance(self, region: str, is_ok: bool) -> None:
        """
        Record a performance event for a region.

        Advances the global tick counter and appends the event to the
        region's sliding window, evicting the oldest entry when the
        window is full.

        Parameters
        ----------
        region : str
            The region that handled the request.
        is_ok : bool
            True for a successful event, False for a failure.
        """
        self.tick += 1

        window = self.registry[region]
        if len(window) >= self.window_size:
            window.pop(0)

        window.append({
            "step": self.tick,
            "type": "high" if is_ok else "low",
        })

    def get_score(self, region: str) -> float:
        """
        Return the current Ghost Score for a region.

        The score reflects recent reliability using exponential decay:
        events closer to the current tick are weighted more heavily.
        A sigmoid function normalises the result to (0, 1), then the
        floor is applied to ensure the region is never fully excluded.

        Parameters
        ----------
        region : str
            The region to evaluate.

        Returns
        -------
        float
            Score in the range [score_floor, 1.0].
        """
        now = self.tick
        events = self.registry[region]

        if not events:
            return 1.0

        low_w = sum(
            exp(-self.decay_rate * (now - e["step"]))
            for e in events
            if e["type"] == "low"
        )
        high_w = sum(
            exp(-self.decay_rate * (now - e["step"]))
            for e in events
            if e["type"] == "high"
        )

        balance = low_w - (high_w * self.recovery_multiplier)
        score = 1 / (1 + exp(balance))

        return max(self.score_floor, min(1.0, score))

    def route(self) -> tuple[str, float]:
        """
        Select a region via weighted random selection.

        Regions with higher Ghost Scores receive proportionally more
        traffic. All regions remain eligible regardless of their score,
        ensuring no region is permanently excluded.

        Returns
        -------
        tuple[str, float]
            The selected region name and its Ghost Score at selection time.
        """
        scores = {r: self.get_score(r) for r in self.regions}
        total = sum(scores.values())

        if total == 0:
            chosen = random.choice(self.regions)
            return chosen, scores[chosen]

        pick = random.uniform(0, total)
        cumulative = 0.0
        for region, score in scores.items():
            cumulative += score
            if pick <= cumulative:
                return region, score

        # Fallback (floating-point edge case)
        return self.regions[0], scores[self.regions[0]]

    # ------------------------------------------------------------------
    # Introspection helpers
    # ------------------------------------------------------------------

    def scores(self) -> dict[str, float]:
        """Return a snapshot of current Ghost Scores for all regions."""
        return {r: self.get_score(r) for r in self.regions}

    def __repr__(self) -> str:
        score_str = ", ".join(
            f"{r}={self.get_score(r):.4f}" for r in self.regions
        )
        return f"GhostBalancerMIT(tick={self.tick}, scores=[{score_str}])"


# ---------------------------------------------------------------------------
# Stress test — Normal → Crisis → Recovery lifecycle (150k ticks)
# ---------------------------------------------------------------------------

def run_stress_test(total_steps: int = 150_000) -> None:
    """
    Simulate a full lifecycle with three distinct phases:

    Phase 1 — Normal     (ticks      0 – 50k):  LATAM at 95% uptime
    Phase 2 — Crisis     (ticks  50k – 100k):   LATAM at  5% uptime
    Phase 3 — Recovery   (ticks 100k – 150k):   LATAM at 95% uptime

    USA and EUROPA maintain stable uptime throughout.
    """
    lb = GhostBalancerMIT(regions=["LATAM", "USA", "EUROPA"])
    stats: Counter = Counter()
    exitos: Counter = Counter()

    print(f"Running lifecycle simulation: {total_steps:,} ticks...\n")
    print("Phase 1: Normal  (0–50k)   | LATAM 95%")
    print("Phase 2: CRISIS  (50k–100k)| LATAM  5%")
    print("Phase 3: Recovery(100k–150k)| LATAM 95%")

    for i in range(total_steps):
        if i < 50_000:
            p_latam = 0.95
        elif i < 100_000:
            p_latam = 0.05
        else:
            p_latam = 0.95

        uptime = {"USA": 0.99, "EUROPA": 0.95, "LATAM": p_latam}

        region, _score = lb.route()
        is_ok = random.random() < uptime[region]

        lb.record_performance(region, is_ok)
        stats[region] += 1
        if is_ok:
            exitos[region] += 1

    print("\n" + "=" * 60)
    print(" FINAL REPORT: COMPLETE LIFECYCLE (150K TICKS)")
    print("=" * 60)

    for r in lb.regions:
        traffic_pct = (stats[r] / total_steps) * 100
        print(
            f"Region {r:^7} | "
            f"Traffic: {traffic_pct:5.2f}% | "
            f"Final Score: {lb.get_score(r):.4f}"
        )

    global_success = (sum(exitos.values()) / total_steps) * 100
    print(f"\nGLOBAL SUCCESS RATE: {global_success:.2f}%")
    print("=" * 60)


if __name__ == "__main__":
    run_stress_test()

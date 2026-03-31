"""
Benchmark: Ghost Balancer v1.0 vs Round Robin
==============================================
Métricas comparadas:
  - Latencia promedio por región y global (ms)
  - Consumo energético estimado (mW por request)
  - Tasa de éxito global
  - Comportamiento en crisis (fase 2)

Modelo de latencia regional:
  Cada región tiene una latencia base. Cuando falla (is_ok=False),
  la latencia se multiplica por un factor de degradación (timeout parcial).
  Los requests fallidos consumen más energía por reintentos implícitos.

Modelo energético:
  - Request exitoso a región sana:    costo base (mW)
  - Request exitoso a región degradada: costo base × 1.4
  - Request fallido:                  costo base × 2.2 (reintento + error handling)

License : MIT
Author  : Ramiro
"""

import random
from math import exp
from collections import defaultdict


# ---------------------------------------------------------------------------
# Parámetros de simulación
# ---------------------------------------------------------------------------

TOTAL_STEPS = 150_000
REGIONS = ["LATAM", "USA", "EUROPA"]

# Latencia base por región (ms) — refleja distancia geográfica típica
BASE_LATENCY = {"LATAM": 28, "USA": 18, "EUROPA": 22}

# Consumo energético base por request (mW) — proporcional a cómputo+red
BASE_ENERGY = {"LATAM": 42, "USA": 35, "EUROPA": 38}

# Multiplicadores cuando la región está en crisis
LATENCY_FAIL_MULT = 6.5   # timeout parcial / retry
ENERGY_FAIL_MULT  = 2.2   # reintento + error handling
ENERGY_DEGRADED_MULT = 1.4  # región marginal pero responde


def get_probs(tick: int) -> dict:
    """Uptime por fase del ciclo de vida."""
    p_latam = 0.95 if tick < 50_000 else (0.05 if tick < 100_000 else 0.95)
    return {"USA": 0.99, "EUROPA": 0.95, "LATAM": p_latam}


def simulate_request(region: str, is_ok: bool, tick: int) -> tuple[float, float]:
    """
    Retorna (latencia_ms, energia_mw) para un request dado.
    Los fallos incrementan latencia y consumo por el overhead de error.
    """
    base_lat = BASE_LATENCY[region]
    base_nrg = BASE_ENERGY[region]

    # Jitter realista (±15%)
    jitter = random.uniform(0.85, 1.15)

    if is_ok:
        # ¿Está en zona de crisis aunque respondió? (región marginal)
        probs = get_probs(tick)
        degraded = probs[region] < 0.5
        energy_mult = ENERGY_DEGRADED_MULT if degraded else 1.0
        latency = base_lat * jitter
        energy  = base_nrg * energy_mult * jitter
    else:
        latency = base_lat * LATENCY_FAIL_MULT * jitter
        energy  = base_nrg * ENERGY_FAIL_MULT  * jitter

    return round(latency, 2), round(energy, 2)


# ---------------------------------------------------------------------------
# Ghost Balancer
# ---------------------------------------------------------------------------

class GhostBalancer:
    def __init__(self, regions, decay_rate=0.2, recovery_mult=2.5,
                 window=30, floor=0.1):
        self.regions = regions
        self.decay   = decay_rate
        self.rmult   = recovery_mult
        self.window  = window
        self.floor   = floor
        self.registry = {r: [] for r in regions}
        self.tick = 0

    def record(self, region, is_ok):
        self.tick += 1
        w = self.registry[region]
        if len(w) >= self.window:
            w.pop(0)
        w.append({"step": self.tick, "type": "high" if is_ok else "low"})

    def score(self, region):
        now, evs = self.tick, self.registry[region]
        if not evs:
            return 1.0
        lw = sum(exp(-self.decay*(now-e["step"])) for e in evs if e["type"]=="low")
        hw = sum(exp(-self.decay*(now-e["step"])) for e in evs if e["type"]=="high")
        return max(self.floor, min(1.0, 1/(1+exp(lw - hw*self.rmult))))

    def route(self):
        sc = {r: self.score(r) for r in self.regions}
        total = sum(sc.values())
        pick, curr = random.uniform(0, total), 0.0
        for r, s in sc.items():
            curr += s
            if pick <= curr:
                return r
        return self.regions[0]


# ---------------------------------------------------------------------------
# Round Robin
# ---------------------------------------------------------------------------

class RoundRobin:
    def __init__(self, regions):
        self.regions = regions
        self._idx = 0

    def route(self):
        r = self.regions[self._idx % len(self.regions)]
        self._idx += 1
        return r

    def record(self, region, is_ok):
        pass  # Round Robin no aprende


# ---------------------------------------------------------------------------
# Runner genérico
# ---------------------------------------------------------------------------

def run_simulation(balancer, label: str) -> dict:
    stats    = defaultdict(int)
    ok_count = defaultdict(int)
    latencies = defaultdict(list)
    energies  = defaultdict(list)

    # Muestras por fase para análisis de crisis
    phase_lat  = {1: [], 2: [], 3: []}
    phase_nrg  = {1: [], 2: [], 3: []}
    phase_ok   = {1: 0,  2: 0,  3: 0}
    phase_total= {1: 0,  2: 0,  3: 0}

    for i in range(TOTAL_STEPS):
        phase = 1 if i < 50_000 else (2 if i < 100_000 else 3)
        probs = get_probs(i)

        region = balancer.route()
        is_ok  = random.random() < probs[region]
        balancer.record(region, is_ok)

        lat, nrg = simulate_request(region, is_ok, i)

        stats[region]      += 1
        latencies[region].append(lat)
        energies[region].append(nrg)
        if is_ok:
            ok_count[region] += 1

        phase_lat[phase].append(lat)
        phase_nrg[phase].append(nrg)
        phase_total[phase] += 1
        if is_ok:
            phase_ok[phase] += 1

    total_ok  = sum(ok_count.values())
    total_all = TOTAL_STEPS
    avg_lat   = sum(sum(v) for v in latencies.values()) / total_all
    avg_nrg   = sum(sum(v) for v in energies.values())  / total_all

    return {
        "label":      label,
        "success_pct": round(total_ok / total_all * 100, 2),
        "avg_latency": round(avg_lat, 2),
        "avg_energy":  round(avg_nrg, 2),
        "total_energy_j": round(sum(sum(v) for v in energies.values()) / 1000, 2),
        "per_region": {
            r: {
                "traffic_pct": round(stats[r] / total_all * 100, 2),
                "success_pct": round(ok_count[r] / stats[r] * 100, 2) if stats[r] else 0,
                "avg_latency": round(sum(latencies[r]) / len(latencies[r]), 2) if latencies[r] else 0,
                "avg_energy":  round(sum(energies[r])  / len(energies[r]),  2) if energies[r] else 0,
            }
            for r in REGIONS
        },
        "phases": {
            p: {
                "avg_latency": round(sum(phase_lat[p])  / len(phase_lat[p]),  2) if phase_lat[p]  else 0,
                "avg_energy":  round(sum(phase_nrg[p])  / len(phase_nrg[p]),  2) if phase_nrg[p]  else 0,
                "success_pct": round(phase_ok[p] / phase_total[p] * 100, 2)     if phase_total[p] else 0,
            }
            for p in [1, 2, 3]
        },
    }


# ---------------------------------------------------------------------------
# Reporte en terminal
# ---------------------------------------------------------------------------

def print_report(ghost: dict, rr: dict):
    PHASE_NAMES = {1: "Normal   (0–50k)", 2: "Crisis  (50–100k)", 3: "Recovery(100–150k)"}
    W = 64

    print("\n" + "="*W)
    print(f"  BENCHMARK: Ghost Balancer v1.0  vs  Round Robin")
    print(f"  Simulation: {TOTAL_STEPS:,} ticks · 3 regions · MIT")
    print("="*W)

    print(f"\n{'MÉTRICA':<30} {'Ghost Balancer':>15} {'Round Robin':>15}")
    print("-"*W)
    print(f"{'Tasa de éxito global':<30} {ghost['success_pct']:>14.2f}% {rr['success_pct']:>14.2f}%")
    print(f"{'Latencia promedio (ms)':<30} {ghost['avg_latency']:>15.2f} {rr['avg_latency']:>15.2f}")
    print(f"{'Consumo promedio (mW/req)':<30} {ghost['avg_energy']:>15.2f} {rr['avg_energy']:>15.2f}")
    print(f"{'Consumo total estimado (J)':<30} {ghost['total_energy_j']:>15.2f} {rr['total_energy_j']:>15.2f}")

    # Deltas
    lat_delta = rr['avg_latency']   - ghost['avg_latency']
    nrg_delta = rr['total_energy_j']- ghost['total_energy_j']
    suc_delta = ghost['success_pct']- rr['success_pct']
    print(f"\n  Ghost Balancer vs Round Robin:")
    print(f"  → Latencia   : {lat_delta:+.2f} ms  ({'mejor' if lat_delta>0 else 'peor'} Ghost)")
    print(f"  → Energía    : {nrg_delta:+.2f} J   ({'mejor' if nrg_delta>0 else 'peor'} Ghost)")
    print(f"  → Éxito      : {suc_delta:+.2f}%   ({'mejor' if suc_delta>0 else 'peor'} Ghost)")

    print(f"\n{'─'*W}")
    print(f"  POR FASE\n{'─'*W}")
    for p, name in PHASE_NAMES.items():
        gp = ghost['phases'][p]
        rp = rr['phases'][p]
        print(f"\n  {name}")
        print(f"  {'':3} {'Latencia(ms)':>14} {'Energía(mW)':>13} {'Éxito%':>9}")
        print(f"  {'Ghost':>7} {gp['avg_latency']:>14.2f} {gp['avg_energy']:>13.2f} {gp['success_pct']:>8.2f}%")
        print(f"  {'RR':>7} {rp['avg_latency']:>14.2f} {rp['avg_energy']:>13.2f} {rp['success_pct']:>8.2f}%")

    print(f"\n{'─'*W}")
    print(f"  POR REGIÓN — Ghost Balancer\n{'─'*W}")
    for r in REGIONS:
        d = ghost['per_region'][r]
        print(f"  {r:<7} tráfico:{d['traffic_pct']:5.1f}%  lat:{d['avg_latency']:6.1f}ms  "
              f"nrg:{d['avg_energy']:5.1f}mW  ok:{d['success_pct']:5.1f}%")

    print(f"\n{'─'*W}")
    print(f"  POR REGIÓN — Round Robin\n{'─'*W}")
    for r in REGIONS:
        d = rr['per_region'][r]
        print(f"  {r:<7} tráfico:{d['traffic_pct']:5.1f}%  lat:{d['avg_latency']:6.1f}ms  "
              f"nrg:{d['avg_energy']:5.1f}mW  ok:{d['success_pct']:5.1f}%")

    print("\n" + "="*W)
    print("  Modelo energético: base(mW) × jitter · fallo=×2.2 · degradada=×1.4")
    print("  Modelo latencia:   base(ms) × jitter · fallo=×6.5 (timeout parcial)")
    print("="*W + "\n")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    random.seed(42)  # Semilla fija para reproducibilidad

    print("Corriendo Ghost Balancer...")
    ghost_result = run_simulation(GhostBalancer(REGIONS), "Ghost Balancer v1.0")

    random.seed(42)  # Misma semilla para comparación justa
    print("Corriendo Round Robin...")
    rr_result = run_simulation(RoundRobin(REGIONS), "Round Robin")

    print_report(ghost_result, rr_result)

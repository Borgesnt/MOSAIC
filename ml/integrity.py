"""Integridade de rodada: valida que os ataques realmente produziram os
intervalos esperados no ground truth.

Contexto: um Job com sidecar.istio.io/inject=false termina o container principal
mas o sidecar segura o pod; o wait_job estourava em 300s e gravava o TIMEOUT
como fim do ataque. Como pipeline/label.py deriva labels SO de timestamps.json,
um timestamp inflado contamina o ground truth inteiro — e o round_done() aceitava
a rodada porque o arquivo existia.

Este modulo existe para essa falha nao passar mais em silencio: valida e, se
something estiver errado, levanta IntegrityError.
"""
from __future__ import annotations

import json
from dataclasses import dataclass


class IntegrityError(RuntimeError):
    """Rodada reprovada nos checks de integridade."""


@dataclass
class AttackSpec:
    name: str
    duration_s: int


# Tolerancias calibradas nos dados reais, nao em palpite.
#
# Spans observados em A1-A3 (medidos): nmap 94-98s, http_enum 50-51s,
# stealth_l7 154-157s. Os valores nominais do config sao 90/45/150, entao o
# excedente real e de ~5s. +-45s absorve jitter de agendamento com folga sem
# aceitar o caso patologico de 302s (Job preso pelo sidecar).
DURATION_TOL_S = 45

# Gaps observados entre ataques consecutivos: 58-86s. O piso de 55s fica
# abaixo do menor gap real para nao reprovar coleta boa, e bem longe do 0s
# (sobreposicao) quecaracteriza o bug do Job preso.
MIN_GAP_S = 55


def check_attacks(
    timestamps,
    specs: dict[str, AttackSpec],
    expected_labels: int | None = None,
    total_samples: int | None = None,
) -> list[str]:
    """Valida os timestamps de ataque. Devolve lista de problemas (vazia = ok)."""
    problems: list[str] = []

    got = {t["technique"]: t for t in timestamps}
    missing = set(specs) - set(got)
    if missing:
        problems.append(f"ataques ausentes em timestamps.json: {sorted(missing)}")
        return problems
    extra = set(got) - set(specs)
    if extra:
        problems.append(f"ataques inesperados em timestamps.json: {sorted(extra)}")

    # 1. spans coerentes com a duracao nominal
    for name, spec in specs.items():
        t = got[name]
        span = t["end"] - t["start"]
        if span <= 0:
            problems.append(f"{name}: span invalido ({span:.1f}s)")
            continue
        if abs(span - spec.duration_s) > DURATION_TOL_S:
            problems.append(
                f"{name}: span {span:.0f}s fora da tolerancia "
                f"(nominal {spec.duration_s}s +- {DURATION_TOL_S}s)"
            )

    # 2. sem sobreposicao e com respiro entre ataques
    ordered = sorted(got.values(), key=lambda t: t["start"])
    for prev, cur in zip(ordered, ordered[1:]):
        gap = cur["start"] - prev["end"]
        if gap < 0:
            problems.append(
                f"sobreposicao: {prev['technique']} ate {prev['end']:.0f} "
                f"invade {cur['technique']} que comeca {cur['start']:.0f}"
            )
        elif gap < MIN_GAP_S:
            problems.append(
                f"gap de apenas {gap:.0f}s entre {prev['technique']} e "
                f"{cur['technique']} (minimo {MIN_GAP_S}s)"
            )

    # 3. ground truth nao degenerado
    if expected_labels and total_samples:
        if expected_labels < 8:
            problems.append(
                f"apenas {expected_labels} labels anomalas: ground truth "
                f"degradado (attackers podem nao ter chegado ao coletor)"
            )
        frac = expected_labels / total_samples
        if frac > 0.75:
            problems.append(
                f"{expected_labels}/{total_samples} amostras anomalas "
                f"({frac:.0%}): janela provavelmente inteira sob ataque"
            )

    return problems


def validate_or_raise(problems: list[str], where: str) -> None:
    if problems:
        raise IntegrityError(f"{where}: " + "; ".join(problems))


def load_specs(config_attacks: dict) -> dict[str, AttackSpec]:
    return {
        name: AttackSpec(name=name, duration_s=int(a["duration_s"]))
        for name, a in config_attacks.items()
    }


if __name__ == "__main__":
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else "timestamps.json"
    specs = {
        "nmap": AttackSpec("nmap", 90),
        "http_enum": AttackSpec("http_enum", 45),
        "stealth_l7": AttackSpec("stealth_l7", 150),
    }
    with open(path) as f:
        ts = json.load(f)
    probs = check_attacks(ts, specs)
    for p in probs:
        print("PROBLEMA:", p)
    print("RESULTADO:", "OK" if not probs else f"REPROVADO ({len(probs)})")
    sys.exit(1 if probs else 0)
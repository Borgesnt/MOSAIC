#!/usr/bin/env python3
"""Orquestrador dos experimentos MOSAIC.

Executa um ciclo completo de um cenário (A/B/hybrid) para uma rodada:
  1. Preflight (namespace ob + Prometheus) e baseline (treino) por train_minutes;
  2. Janela de teste com injeção de ataques (nmap T1046, http_enum T1110,
     stealth_l7 T1110/T1078) com timestamps registrados;
  3. Coleta -> fusão -> rotulação -> modelagem (IsolationForest) -> avaliação;
  4. Overhead (CPU/mem) dos componentes de monitoramento (H2);
  5. Artefatos salvos em results/<cenario>/round<i>/.

Cada rodada usa seed = experiment.seed + round (independência entre repetições).

Uso:
    python3 ml/run_experiment.py <scenario> <round> [--skip-train]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd
import yaml

from pipeline.collect import collect
from pipeline.fuse import fuse
from pipeline.label import _epoch_seconds, label as apply_labels
from ml.model import AnomalyDetector
from ml.evaluate import evaluate
from ml.integrity import check_attacks, load_specs

CONFIG = yaml.safe_load((ROOT / "pipeline" / "config.yaml").read_text())
EXP = CONFIG["experiment"]

# overrides p/ teste rápido (ambiente): MOSAIC_TRAIN_MIN, MOSAIC_TEST_MIN
if os.environ.get("MOSAIC_TRAIN_MIN"):
    EXP["train_minutes"] = int(os.environ["MOSAIC_TRAIN_MIN"])
if os.environ.get("MOSAIC_TEST_MIN"):
    EXP["test_minutes"] = int(os.environ["MOSAIC_TEST_MIN"])
if os.environ.get("MOSAIC_WARMUP_MIN"):
    EXP["warmup_minutes"] = int(os.environ["MOSAIC_WARMUP_MIN"])

ATTACKS = CONFIG["attacks"]
MARGIN = 75  # s de lookback extra p/ rate[1m]

SCEN_FEATS = {
    s: CONFIG["scenarios"][s]["features"] for s in ("A", "B", "hybrid")
}


def now_ts() -> float:
    return time.time()


def preflight(context: str, prometheus_url: str, log) -> None:
    """Verifica pré-requisitos do round antes de coletar (evita rodadas vazias)."""
    import requests
    out = run_kubectl(context, ["get", "ns", "ob"])
    if "Error" in out or "No resources" in out:
        print(f"[preflight] FALHOU: namespace ob não responde no ctx {context}\n{out}",
              flush=True, file=log)
        raise SystemExit(f"[preflight] namespace ob indisponível em {context}")
    ready = False
    for attempt in range(10):
        try:
            r = requests.get(f"{prometheus_url}/-/ready", timeout=10)
            if r.status_code == 200:
                ready = True
                break
        except Exception:
            pass
        print(f"[preflight] prometheus não pronto ({attempt + 1}/10), aguardando...",
              flush=True, file=log)
        time.sleep(6)
    if not ready:
        raise SystemExit(f"[preflight] Prometheus {prometheus_url} indisponível")
    print(f"[preflight] OK: ob + Prometheus {prometheus_url}", flush=True)


def check_collects(train_df, test_df, log) -> None:
    """Failsafe: aborta a rodada se a coleta gerou dados insuficientes."""
    n_tr, n_te = len(train_df), len(test_df)
    print(f"[failsafe] train={n_tr} test={n_te}", flush=True, file=log)
    if n_tr < 20 or n_te < 20:
        raise SystemExit(f"[failsafe] dados insuficientes (train={n_tr}, test={n_te})")
    nan_frac = float(test_df.isna().mean().mean())
    if nan_frac > 0.3:
        raise SystemExit(f"[failsafe] alta fração de NaN no teste ({nan_frac:.2f})")
    print(f"[failsafe] OK (NaN={nan_frac:.3f})", flush=True)


def run_kubectl(context: str, args: list[str], timeout: int = 120) -> str:
    cmd = ["kubectl", "--context", context] + args
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return proc.stdout + proc.stderr


def job_name(job_file: Path) -> str:
    """Nome do Job conforme metadata.name do YAML (não confiar no nome do arquivo)."""
    try:
        return yaml.safe_load(job_file.read_text())["metadata"]["name"]
    except Exception:
        return job_file.stem


def wait_job(context: str, name: str, ns: str, max_wait: int, log):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        out = run_kubectl(context, ["get", "job", name, "-n", ns,
                                    "-o", "jsonpath={.status.succeeded}{'|'}{.status.failed}"])
        out = out.strip().split("|")
        try:
            if int(out[0]) >= 1:
                return True
            if int(out[1]) >= 1:
                return True
        except (ValueError, IndexError):
            pass
        time.sleep(3)
    print(f"[experiment] wait_job TIMEOUT: job={name} ns={ns} após {max_wait}s", flush=True, file=log)
    return False


def run_attack(context: str, job_file: str, ns: str, log, label: str):
    """Aplica o Job de ataque, aguarda conclusão e retorna (start, end)."""
    name = job_name(Path(job_file))
    run_kubectl(context, ["delete", "job", name, "-n", ns, "--ignore-not-found"])
    time.sleep(2)
    start = now_ts()
    print(f"[experiment] ataque {label}: início {start:.3f}", flush=True, file=log)
    out = run_kubectl(context, ["apply", "-f", str(job_file)])
    ok = wait_job(context, name, ns, 300, log)
    end = now_ts()
    if not ok:
        diag = run_kubectl(context, ["get", "job", name, "-n", ns, "-o", "yaml"])
        pods = run_kubectl(context, ["get", "pods", "-n", ns, "-l", f"job-name={name}",
                                     "-o", "jsonpath={range .items[*]}{.metadata.name}{' status='}{.status.phase}{' ready='}{.status.containerStatuses[*].ready}{'\n'}{end}"])
        logs = run_kubectl(context, ["logs", "-n", ns, "-l", f"job-name={name}",
                                     "--tail=20", "--all-containers"])
        print(f"[experiment] ataque {label}: FALHOU/INCOMPLETO apply={out.strip()!r}\n"
              f"--- job ---\n{diag}\n--- pods ---\n{pods}\n--- logs ---\n{logs}\n",
              flush=True, file=log)
    else:
        print(f"[experiment] ataque {label}: apply={out.strip()!r}", flush=True, file=log)
    print(f"[experiment] ataque {label}: fim {end:.3f}", flush=True, file=log)
    # A janela real do ataque (impressa pelo próprio Job) exclui preflight e
    # agendamento do pod; o relógio do orquestrador fica como fallback.
    job_logs = run_kubectl(context, ["logs", "-n", ns, f"job/{name}", "-c", job_container(Path(job_file))])
    window = parse_window(job_logs)
    if window:
        print(f"[experiment] ataque {label}: MOSAIC_WINDOW {window[0]:.0f}-{window[1]:.0f} "
              f"(relógio local {start:.0f}-{end:.0f})", flush=True, file=log)
        start, end = window
    else:
        print(f"[experiment] ataque {label}: sem MOSAIC_WINDOW, usando relógio local",
              flush=True, file=log)
    run_kubectl(context, ["delete", "job", name, "-n", ns, "--ignore-not-found"])
    return start, end


def parse_window(text: str):
    m = re.search(r"MOSAIC_WINDOW start=(\d+) end=(\d+)", text or "")
    if not m:
        return None
    s, e = float(m.group(1)), float(m.group(2))
    return (s, e) if e > s else None


def job_container(job_file: Path) -> str:
    doc = yaml.safe_load(job_file.read_text())
    return doc["spec"]["template"]["spec"]["containers"][0]["name"]


def write_integrity(out_dir: Path, timestamps, labeled) -> bool:
    specs = load_specs(ATTACKS)
    total = int(len(labeled))
    n_anom = int(labeled["label"].sum()) if "label" in labeled else 0
    problems = check_attacks(timestamps, specs, n_anom, total)
    ts = _epoch_seconds(pd.DatetimeIndex(labeled.index))
    lines = ["APROVADO" if not problems else "REPROVADO"]
    for t in sorted(timestamps, key=lambda x: x["start"]):
        n = int(((ts + 7.5 >= t["start"]) & (ts - 7.5 <= t["end"])).sum())
        lines.append(f"span {t['technique']}={t['end'] - t['start']:.0f}s amostras={n}")
    lines.append(f"anomalas={n_anom}/{total}")
    lines += [f"PROBLEMA: {p}" for p in problems]
    (out_dir / "integrity.txt").write_text("\n".join(lines) + "\n")
    print("[integrity] " + " | ".join(lines), flush=True)
    return not problems


def collect_overhead(scenario: str, out_path: Path):
    """Overhead (CPU/RAM) dos componentes de observabilidade via cAdvisor."""
    base = CONFIG["scenarios"][scenario]["prometheus"]
    import requests
    queries = {
        "mem_prometheus_bytes": "sum(container_memory_working_set_bytes{namespace='monitoring', container='prometheus'})",
        "cpu_prometheus_core": "sum(rate(container_cpu_usage_seconds_total{namespace='monitoring', container='prometheus'}[5m]))",
        "mem_cilium_bytes": "sum(container_memory_working_set_bytes{namespace='kube-system', container='cilium-agent'})",
        "cpu_cilium_core": "sum(rate(container_cpu_usage_seconds_total{namespace='kube-system', container='cilium-agent'}[5m]))",
        "mem_cilium_operator_bytes": "sum(container_memory_working_set_bytes{namespace='kube-system', container=~'cilium-operator.*'})",
        "cpu_cilium_operator_core": "sum(rate(container_cpu_usage_seconds_total{namespace='kube-system', container=~'cilium-operator.*'}[5m]))",
        "total_mem_bytes": "sum(container_memory_working_set_bytes)",
        "total_cpu_core": "sum(rate(container_cpu_usage_seconds_total[5m]))",
    }
    if scenario != "A":
        queries.update({
            "mem_istiod_bytes": "sum(container_memory_working_set_bytes{namespace='istio-system', container='discovery'})",
            "cpu_istiod_core": "sum(rate(container_cpu_usage_seconds_total{namespace='istio-system', container='discovery'}[5m]))",
            "mem_sidecars_bytes": "sum(container_memory_working_set_bytes{namespace='ob', container='istio-proxy'})",
            "cpu_sidecars_core": "sum(rate(container_cpu_usage_seconds_total{namespace='ob', container='istio-proxy'}[5m]))",
        })
    rows = {}
    for name, expr in queries.items():
        try:
            resp = requests.get(f"{base}/api/v1/query",
                                params={"query": expr}, timeout=30).json()
            vals = [float(r["value"][1]) for r in resp["data"]["result"]]
            rows[name] = vals[0] if vals else float("nan")
        except Exception as exc:
            rows[name] = float("nan")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pd.Series(rows).to_csv(out_path, header=True)
    print(f"[experiment] overhead salvo: {out_path}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", choices=["A", "B", "hybrid"])
    ap.add_argument("round", type=int)
    ap.add_argument("--skip-train", action="store_true",
                    help="pula a janela de baseline (usa coletas anteriores)")
    args = ap.parse_args()

    scen = args.scenario
    cfg = CONFIG["scenarios"][scen]
    context = cfg["cluster"]
    feats = SCEN_FEATS[scen]

    out_dir = ROOT / "results" / scen / f"round{args.round}"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Congela a configuração efetiva (inclusive overrides de ambiente) para
    # que uma reanálise futura não misture parâmetros de rodadas diferentes.
    (out_dir / "run_config.yaml").write_text(yaml.safe_dump(CONFIG, sort_keys=False))
    log = open(out_dir / "experiment.log", "w")
    seed = EXP.get("seed", 42) + args.round
    log.write(f"[experiment] cenário={scen} rodada={args.round} seed={seed} "
              f"início={datetime.now(timezone.utc).isoformat()}\n")

    # 0. garante namespace de ataques + rbac + preflight de saúde
    run_kubectl(context, ["apply", "-f", str(ROOT / "attacks" / "namespace.yaml")])
    run_kubectl(context, ["apply", "-f", str(ROOT / "attacks" / "rbac.yaml")])
    preflight(context, cfg["prometheus"], log)

    # 1. baseline de treino. Com --skip-train, reutiliza a janela histórica
    # imediatamente anterior, sem deixar t_train0 indefinido.
    train_secs = EXP["train_minutes"] * 60
    t_train0 = now_ts() - MARGIN
    if not args.skip_train:
        if args.round == 1 and EXP.get("warmup_minutes"):
            w = EXP["warmup_minutes"] * 60
            print(f"[experiment] warm-up ({EXP['warmup_minutes']}min) "
                  f"antes do baseline da rodada 1...", flush=True)
            time.sleep(w)
        t_train0 = now_ts() - MARGIN
        print(f"[experiment] coleta baseline ({EXP['train_minutes']}min)...", flush=True)
        time.sleep(train_secs)
    t_train1 = now_ts() - MARGIN
    if args.skip_train:
        t_train0 = t_train1 - train_secs
    print(f"[experiment] consultando treino [{t_train0:.0f},{t_train1:.0f}]", flush=True)
    train_raw = out_dir / "train_raw.parquet"
    collect(scen, t_train0, t_train1, str(train_raw))

    # 2. janela de teste + ataques (offsets lidos do config)
    t_test0 = now_ts() + 5
    schedule = sorted(
        ((name, a["namespace"], a["duration_s"], a["offset_s"], a["job_file"])
         for name, a in ATTACKS.items()),
        key=lambda x: x[3],
    )
    timestamps = []
    attack_threads = {}
    import threading
    def worker(name, ns, job_file, dur, offset):
        time.sleep(offset)
        s, e = run_attack(context, job_file, ns, log, name)
        timestamps.append({"technique": name, "start": s, "end": e})

    for name, ns, dur, offset, job_file_name in schedule:
        job_file = ROOT / "attacks" / job_file_name
        t = threading.Thread(target=worker, args=(name, ns, job_file, dur, offset), daemon=True)
        t.start()
        attack_threads[name] = t

    test_secs = EXP["test_minutes"] * 60
    # A coleta deve cobrir tanto a duração declarada do teste quanto o último
    # ataque (offset + duração + margem de agendamento). Antes, test_minutes
    # era lido mas não influenciava a duração real da rodada.
    last_end = max(a["offset_s"] + a["duration_s"] for a in ATTACKS.values())
    window_end = t_test0 + max(test_secs, last_end + 170)
    print(f"[experiment] janela de teste ({EXP['test_minutes']}min) c/ ataques... "
          f"(fim esperado {datetime.fromtimestamp(window_end, timezone.utc):%H:%M:%S})",
          flush=True)
    while now_ts() < window_end:
        time.sleep(10)
    for t in attack_threads.values():
        t.join(timeout=60)
    t_test1 = now_ts()
    for ns in {a["namespace"] for a in ATTACKS.values()}:
        run_kubectl(context, ["delete", "job", "-n", ns, "--all", "--ignore-not-found"])

    ts_file = out_dir / "timestamps.json"
    with open(ts_file, "w") as f:
        json.dump(timestamps, f, indent=2)
    print(f"[experiment] timestamps salvos: {ts_file}", flush=True)

    # 3. coleta do teste + fusão + rótulos + modelo
    test_raw = out_dir / "test_raw.parquet"
    collect(scen, t_test0 - MARGIN, t_test1, str(test_raw))

    train_df, test_df = fuse(scen, str(train_raw), str(test_raw), str(out_dir))
    check_collects(train_df, test_df, log)
    labeled = apply_labels(str(out_dir / "test_features.parquet"),
                           str(ts_file), str(out_dir / "labeled.parquet"))
    integrity_ok = write_integrity(out_dir, timestamps, labeled)

    seed = EXP.get("seed", 42) + args.round
    det = AnomalyDetector(scen, seed=seed).fit(train_df)
    scores, preds, latency, fit_time = det.predict(test_df)
    labeled = labeled.copy()
    labeled["score"] = scores
    labeled["pred"] = preds
    labeled["latency_infer"] = latency
    labeled.to_parquet(out_dir / "labeled_pred.parquet")

    metrics = evaluate(str(out_dir / "labeled_pred.parquet"),
                       str(out_dir / "metrics.csv"))
    metrics["scenario"] = scen
    metrics["round"] = args.round
    metrics["seed"] = seed
    metrics["fit_time_s"] = round(fit_time, 3)
    metrics["infer_latency_s"] = round(latency, 4)
    pd.Series(metrics).to_csv(out_dir / "metrics.csv", header=True)

    # 4. overhead (H2)
    collect_overhead(scen, out_dir / "overhead.csv")

    log.write(f"[experiment] fim={datetime.now(timezone.utc).isoformat()}\n")
    log.close()
    if not integrity_ok:
        print(f"[experiment] REPROVADO na integridade cenário={scen} rodada={args.round}",
              flush=True)
        sys.exit(2)
    print(f"[experiment] CONCLUÍDO cenário={scen} rodada={args.round} -> {out_dir}", flush=True)


if __name__ == "__main__":
    main()

# Benchmarks externos

Estes dados complementam, mas não substituem, o experimento principal. O
resultado principal do TCC deve vir das mesmas cargas, ataques, hardware e
janelas temporais nos cenários A, B e híbrido. CIC-IDS2017 e NF-UNSW-NB15-v2
não possuem telemetria Istio/L7 sob mTLS e, por isso, não podem demonstrar que
a arquitetura MOSAIC é superior.

Use-os em uma seção de validação externa: treine e avalie apenas as variáveis
compatíveis com fluxo/rede, informe a tabela de mapeamento de atributos e trate
o resultado como generalização do detector eBPF, não como comparação direta da
arquitetura híbrida.

O conjunto AttackMate contém cenário rotulado de movimentação lateral e pode
ser obtido e verificado assim:

```bash
.venv/bin/python scripts/datasets.py fetch attackmate_lateral_movement
.venv/bin/python scripts/datasets.py inspect attackmate_lateral_movement
```

Os demais conjuntos exigem aceite ou seleção de arquivos na fonte oficial; por
isso o projeto não baixa cópias de origem incerta automaticamente. Registre
data, URL, licença e checksum dos artefatos utilizados em `datasets/raw/`.

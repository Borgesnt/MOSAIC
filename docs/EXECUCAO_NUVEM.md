# Execução econômica em nuvem

## Escolha recomendada: VM no Google Cloud, com Kind

Para o experimento final, use uma VM Ubuntu com ao menos 8 vCPUs e 32 GB de
RAM e execute Kind nela; isso evita depender de três VMs e mantém a topologia
de três nós do Kind. Clientes novos recebem US$ 300 em créditos por 90 dias.
Crie um orçamento com alerta, aplique um rótulo `mosaic-tcc` e desligue a VM
fora das coletas. Não use GKE para este caso: a VM com Kind é mais simples e
reproduzível para um laboratório temporário.

1. Crie a VM Ubuntu e restrinja SSH ao seu IP.
2. Copie o diretório `MOSAIC` para a VM.
3. Execute `bash scripts/setup-host.sh`, saia e entre novamente na sessão.
4. Execute `bash scripts/bootstrap.sh` e os scripts de criação de cluster.
5. Faça primeiro uma rodada de fumaça com `MOSAIC_TRAIN_MIN=2` e
   `MOSAIC_TEST_MIN=11`; depois execute as dez rodadas oficiais.
6. Exporte `results/`, destrua clusters Kind e desligue ou exclua a VM.

## Oracle Cloud Always Free: somente teste de fumaça

A cota Always Free atual documentada para Ampere A1 equivale a 2 OCPUs e 12 GB
de RAM. Ela é útil para validar instalação e uma coleta reduzida, mas não para
o experimento final com Online Boutique, Prometheus, Cilium, Istio e três nós.
Além disso, A1 é ARM; confirme que todas as imagens usadas possuem suporte
multiarquitetura.

## AWS Academy: uso das quatro horas

Reserve-as para uma demonstração curta: uma rodada de fumaça, captura de telas
e verificação de mTLS/telemetria. Não tente obter as dez rodadas completas
nesse intervalo.

## Segurança e controle de custo

Nunca exponha Prometheus, Grafana ou a API Kubernetes publicamente. Restrinja
SSH, use túnel SSH para portas locais, defina orçamento/alerta e remova os
recursos ao final da coleta.

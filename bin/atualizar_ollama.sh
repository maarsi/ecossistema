#!/usr/bin/env bash
# Atualiza o Ollama pelo instalador oficial, com VERSAO FIXADA. As configuracoes moram em drop-ins
# (/etc/systemd/system/ollama.service.d/override.conf e 10-desempenho.conf), que o instalador NAO toca.
# Rodar no terminal da Ubuntu:  bash ~/ecossistema/bin/atualizar_ollama.sh [versao]   (padrao abaixo)
# Antes: nenhum claude -p do C40 nem bateria usando o Ollama.
set -uo pipefail
ALVO="${1:-0.40.25}"
LOG=/mnt/nvme_lexar/logs/ollama_atualizacao_$(date +%Y%m%d_%H%M).txt
exec > >(tee -a "$LOG") 2>&1
ATUAL=$(ollama --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | tail -1)
echo "antes: $ATUAL  alvo: $ALVO"
ollama list | awk 'NR>1{print $1, $2}' | sort > /tmp/ollama_antes.txt
sudo -v || exit 1
sudo cp -a /usr/local/bin/ollama "/usr/local/bin/ollama.$ATUAL.bak" && echo "copia do binario antigo: /usr/local/bin/ollama.$ATUAL.bak"
curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION="$ALVO" sh || { echo "FALHOU o instalador"; exit 1; }
sudo systemctl daemon-reload; sudo systemctl restart ollama; sleep 5
echo "depois: $(ollama --version)"
systemctl show ollama -p Environment | tr ' ' '\n' | grep -E 'OLLAMA_(MODELS|HOST|FLASH|KV|KEEP)'
ollama list | awk 'NR>1{print $1, $2}' | sort > /tmp/ollama_depois.txt
diff /tmp/ollama_antes.txt /tmp/ollama_depois.txt && echo "MODELOS IGUAIS (nomes e digests)"
echo "Para voltar: sudo systemctl stop ollama; sudo cp /usr/local/bin/ollama.$ATUAL.bak /usr/local/bin/ollama; sudo systemctl start ollama"
echo "Log: $LOG"

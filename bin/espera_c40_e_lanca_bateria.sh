#!/bin/bash
# Espera o C40 ficar 60 min seguidos sem sessao (claude -p do C40) e entao lanca a bateria NVIDIA (ADENDO_01).
P=/mnt/nvme_lexar/bateria_nvidia_20261220; L=$P/logs/espera_c40.log; livre=0
echo "$(date '+%F %T') espera iniciada (pid $$)" >> $L
while true; do
  if pgrep -f "claude -p Voce (e o agente desta frente|encerrou o turno)" >/dev/null || pgrep -f relanca_tarefa.sh >/dev/null; then livre=0
  else livre=$((livre+5)); fi
  if [ $livre -ge 60 ]; then
    echo "$(date '+%F %T') C40 parado ha 60 min: lancando bateria" >> $L
    cd $P && nohup setsid /bin/bash ~/ecossistema/bin/relanca_tarefa_eco.sh $P ADENDO_01 agente_nvidia 3 >/dev/null 2>&1 < /dev/null &
    exit 0
  fi
  sleep 300
done

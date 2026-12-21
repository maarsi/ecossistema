#!/bin/bash
# relanca_tarefa.sh <pasta> <ADENDO_NN> <nome do log> [tentativas=3] [pidfile de um vigia anterior a esperar]
# Igual ao relanca_agente.sh, mas para TAREFA NOVA: opcionalmente espera o vigia anterior terminar, sobe o agente em sessao nova
# e retoma a mesma sessao se ele encerrar sem gravar FIM_<ADENDO_NN> ou PAROU_<ADENDO_NN> no STATUS.md. Rodar com nohup setsid.
P="$1"; A="$2"; L="$3"; N="${4:-3}"; ESP="$5"
cd "$P" || exit 1; mkdir -p logs
LOG="logs/$L.jsonl"; ERR="logs/$L.err"; VIG="logs/$L.vigia.log"; PIDF="logs/$L.pid"
if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; then echo "$(date '+%F %T') ja ha vigia vivo: nao subo outro" >> "$VIG"; exit 0; fi
echo $$ > "$PIDF"
if [ -n "$ESP" ]; then
  echo "$(date '+%F %T') esperando o vigia anterior ($ESP)" >> "$VIG"
  while [ -f "$ESP" ] && kill -0 "$(cat "$ESP" 2>/dev/null)" 2>/dev/null; do sleep 30; done
  echo "$(date '+%F %T') vigia anterior terminou" >> "$VIG"
fi
OPC=(--permission-mode acceptEdits --allowedTools Bash,Read,Write,Edit,Glob,Grep,TodoWrite --output-format stream-json --verbose --max-turns 900)
MSG1="Voce e o agente desta tarefa de configuracao do ecossistema e esta comecando uma SESSAO NOVA nesta pasta. Leia, nesta ordem: ~/ecossistema/CLAUDE.md, $A.md (a tarefa e a regra de execucao) e STATUS.md. Depois execute tudo o que o $A.md pede, sem refazer o que ja esta pronto. Nao encerre o turno enquanto houver processo seu rodando, nem antes de gravar no STATUS.md a linha FIM_$A."
MSG2="Voce encerrou o turno sem gravar no STATUS.md a linha FIM_$A, portanto o trabalho do $A.md nao terminou, e o que estava em segundo plano pode ter morrido. Releia a regra de execucao do $A.md, confira pelo PID o que ainda roda e continue ate concluir. Se algo impedir de verdade a conclusao, grave no STATUS.md a linha PAROU_$A: motivo, e encerre."
t=1
while [ "$t" -le "$N" ]; do
  ini=$(date +%s); echo "$(date '+%F %T') tentativa $t de $N" >> "$VIG"
  if [ "$t" -eq 1 ]; then claude -p "$MSG1" "${OPC[@]}" >> "$LOG" 2>> "$ERR" < /dev/null
  else
    SID=$(grep -o '"session_id":"[^"]*"' "$LOG" | tail -n 1 | cut -d'"' -f4)
    if [ -z "$SID" ]; then echo "$(date '+%F %T') sem sessao para retomar: paro" >> "$VIG"; break; fi
    claude -p "$MSG2" --resume "$SID" "${OPC[@]}" >> "$LOG" 2>> "$ERR" < /dev/null
  fi
  dur=$(( $(date +%s) - ini )); echo "$(date '+%F %T') tentativa $t terminou em ${dur} s" >> "$VIG"
  if grep -q "^FIM_$A" STATUS.md; then echo "$(date '+%F %T') FIM_$A gravado: concluido" >> "$VIG"; break; fi
  if grep -q "^PAROU_$A" STATUS.md; then echo "$(date '+%F %T') agente parou: $(grep "^PAROU_$A" STATUS.md | tail -n 1)" >> "$VIG"; break; fi
  if [ "$dur" -lt 120 ]; then echo "$(date '+%F %T') terminou em menos de 2 min sem marcador (limite de uso ou erro?): nao insisto" >> "$VIG"; break; fi
  t=$((t+1))
done
echo "$(date '+%F %T') fim do vigia do agente" >> "$VIG"; rm -f "$PIDF"

#!/usr/bin/env bash
# Atualiza UM container por vez, com copia dos dados antes e volta automatica se nao responder.
# Uso: atualizar_container.sh changedetection|portainer|open-webui VERSAO
# Politica (07/10/2026): manual, um por vez, copia antes, versao fixada (nunca :latest).
# O osrm fica FORA: e pinado por digest. O container antigo e parado e renomeado, nao apagado.
set -uo pipefail
C="${1:?container}"; V="${2:?versao}"
case "$C" in
 changedetection) IMG=ghcr.io/dgtlmoon/changedetection.io:$V; DADOS="$HOME/changedetection-data"
   OP=(--restart unless-stopped -p 5005:5000 -v "$DADOS:/datastore"); URL=http://127.0.0.1:5005/;;
 portainer) IMG=portainer/portainer-ce:$V; DADOS=portainer_data
   OP=(--restart always -p 9443:9443 -v portainer_data:/data -v /var/run/docker.sock:/var/run/docker.sock); URL=https://127.0.0.1:9443/api/system/status;;
 open-webui) IMG=ghcr.io/open-webui/open-webui:$V; DADOS=open-webui
   OP=(--restart always -p 3000:8080 -v open-webui:/app/backend/data); URL=http://127.0.0.1:3000/api/version;;
 *) echo "container nao previsto: $C"; exit 2;;
esac
S=$(date +%Y%m%d_%H%M%S); DEST=/mnt/nvme_lexar/backups_containers; mkdir -p "$DEST"; chmod 700 "$DEST"
ARQ="$DEST/${C}_$S.tar.gz"; ANT="${C}_antes_$S"
POL=$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$C") || exit 1
docker image inspect "$IMG" >/dev/null 2>&1 || docker pull -q "$IMG" || { echo "FALHOU o download; nada foi alterado"; exit 1; }
docker stop -t 30 "$C" >/dev/null || exit 1
if ! docker run --rm -v "$DADOS:/o:ro" -v "$DEST:/d" --entrypoint tar ubuntu:24.04 -czf "/d/$(basename "$ARQ")" -C /o . || ! gzip -t "$ARQ"; then
  echo "FALHOU a copia; religando o antigo"; docker start "$C"; exit 1; fi
echo "copia: $ARQ $(du -h "$ARQ" | cut -f1), $(tar -tzf "$ARQ" | wc -l) itens"
docker rename "$C" "$ANT"; docker update --restart no "$ANT" >/dev/null
docker run -d --name "$C" "${OP[@]}" "$IMG" >/dev/null
ok=0; for _ in $(seq 60); do sleep 3; if [ "$(curl -sk -m 8 -o /dev/null -w '%{http_code}' "$URL")" = 200 ]; then ok=$((ok+1)); else ok=0; fi; [ $ok -ge 3 ] && break; done
if [ $ok -ge 3 ]; then echo "OK: $C em $V. Antigo parado: $ANT (apagar depois de alguns dias)"; exit 0; fi
echo "NAO RESPONDEU; ultimas linhas:"; docker logs --tail 15 "$C" 2>&1 | cut -c1-200
docker rm -f "$C" >/dev/null
docker run --rm -v "$DADOS:/o" -v "$DEST:/d" --entrypoint sh ubuntu:24.04 -c "find /o -mindepth 1 -delete && tar -xzf /d/$(basename "$ARQ") -C /o" || { echo "FALHOU A RESTAURACAO dos dados; copia intacta em $ARQ"; exit 3; }
docker rename "$ANT" "$C"; docker update --restart "$POL" "$C" >/dev/null; docker start "$C" >/dev/null; echo "VOLTEI para a versao anterior com os dados de antes"; exit 1

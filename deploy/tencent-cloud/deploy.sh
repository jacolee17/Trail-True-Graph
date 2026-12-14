#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

cd "${SCRIPT_DIR}"

if [ ! -f "${SCRIPT_DIR}/server.env" ]; then
  cp "${SCRIPT_DIR}/server.env.example" "${SCRIPT_DIR}/server.env"
  echo "[deploy] 已自动生成 deploy/tencent-cloud/server.env（如需启用 L1 全网检索，请编辑填入 ARK_API_KEY）"
fi

mkdir -p "${SCRIPT_DIR}/runtime"

if [ "${SKIP_GIT_PULL:-0}" != "1" ]; then
  BRANCH="$(git -C "${REPO_ROOT}" rev-parse --abbrev-ref HEAD)"
  ORIGIN_URL="$(git -C "${REPO_ROOT}" remote get-url origin)"
  echo "[deploy] 拉取最新代码 (${BRANCH})..."
  PULLED=0
  CANDIDATES=("${ORIGIN_URL}")
  if [[ "${ORIGIN_URL}" == *"https://github.com/"* ]]; then
    GITHUB_URL="https://github.com/${ORIGIN_URL#*https://github.com/}"
    CANDIDATES=(
      "https://gh-proxy.org/${GITHUB_URL}"
      "https://ghfast.top/${GITHUB_URL}"
      "${GITHUB_URL}"
    )
  fi
  for FETCH_URL in "${CANDIDATES[@]}"; do
    echo "[deploy] 尝试源: ${FETCH_URL}"
    if git -C "${REPO_ROOT}" \
      -c http.version=HTTP/1.1 \
      -c http.lowSpeedLimit=1000 \
      -c http.lowSpeedTime=15 \
      fetch --progress "${FETCH_URL}" "${BRANCH}"; then
      git -C "${REPO_ROOT}" merge --ff-only FETCH_HEAD
      PULLED=1
      break
    fi
    echo "[deploy] 该源超时或失败，切换下一个源..."
  done
  if [ "${PULLED}" != "1" ]; then
    echo "[deploy] 拉取失败，请检查网络或手动拉取后使用 SKIP_GIT_PULL=1 ./deploy.sh" >&2
    exit 1
  fi
fi

echo "[deploy] 构建并启动 Trail-True-Graph 后端容器..."
docker compose --env-file ./server.env up -d --build --remove-orphans

echo "[deploy] 等待健康检查通过..."
for i in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:4180/api/health >/dev/null 2>&1; then
    echo "[deploy] 后端已就绪："
    curl -fsS http://127.0.0.1:4180/api/health
    echo ""
    exit 0
  fi
  sleep 1
done

echo "[deploy] 健康检查超时，请查看容器日志：docker compose logs --tail=80" >&2
exit 1

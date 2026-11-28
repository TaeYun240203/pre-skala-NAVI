# 클러스터 배포 런북

namespace `psh-14` 에 앱, 계정, 하네스, 채팅, 볼트, 볼트 전용 Postgres, 컴퓨터 중계, 워크스페이스를 올릴 때 사람이 직접 하는 일을 순서대로 적습니다. Argo CD 는 `k8s/` 만 반영하고 Secret 은 만들지 못하므로(TEAM_GUIDE.md 6장) Secret 은 이 문서의 명령으로 만듭니다.

배포는 두 단계입니다.

- Stage A: 내부 토큰 강화, 볼트와 `vault-postgres`, 자원 재배분, 이 런북. 워크스페이스는 아직 없습니다.
- Stage B: 워크스페이스 Pod(자리 5개), 중계의 자리 요청, browse.

모든 명령은 판교캠퍼스 호스트에서 실행합니다. 값은 어떤 명령으로도 화면에 출력하지 않습니다. Coding Agent 가 이 명령을 실행하더라도 출력에는 값이 나오지 않게 짰습니다. 값을 확인하는 명령(`echo`, `printenv`, `kubectl get secret ... -o yaml`)은 실행하지 않습니다.

## 1. 캠퍼스 호스트 접속과 kubeconfig 갱신

내 Mac 에서 접속합니다.

```bash
ssh -o ProxyCommand="tailscale nc %h %p" hyeokx@100.121.33.19
```

호스트 셸에서 환경을 맞추고 kubeconfig 를 새 파일로 바꿉니다. Token 은 24시간마다 만료되고 클러스터가 매일 06시·18시에 새 kubeconfig 를 Secret `team-kubeconfig` 에 넣습니다(TEAM_GUIDE.md 8장). 이미 `Unauthorized` 가 나오면 운영진에게 새 파일을 요청합니다.

```bash
export KUBECONFIG=~/psh-14.kubeconfig PATH=/opt/homebrew/bin:$PATH
cd ~ && kubectl get secret team-kubeconfig -o jsonpath='{.data.kubeconfig}' | base64 -d > psh-14.kubeconfig.new && mv psh-14.kubeconfig.new psh-14.kubeconfig
kubectl get pods
```

내 Mac 에서 한 줄씩 호스트로 보낼 때는 아래 함수를 씁니다. 3장의 dry-run 처럼 Mac 의 파일을 호스트의 `kubectl` 에 넘길 때 필요합니다.

```bash
campus() { ssh -o BatchMode=yes -o ProxyCommand="tailscale nc %h %p" hyeokx@100.121.33.19 "export KUBECONFIG=\$HOME/psh-14.kubeconfig PATH=/opt/homebrew/bin:\$PATH; $*"; }
campus kubectl get pods
```

## 2. Secret 만들기

### 2.1 지금 있는 Secret 확인

`account-env` 에 `INTERNAL_TOKEN` 키가 있어야 합니다. 앱, 하네스, 채팅, 볼트, 중계가 모두 이 키를 읽고, 키가 없으면 Pod 가 시작하지 않습니다. 값은 출력하지 않고 길이만 봅니다.

```bash
test "$(kubectl get secret account-env -o jsonpath='{.data.INTERNAL_TOKEN}' | wc -c)" -gt 0 && echo "INTERNAL_TOKEN 있음" || echo "INTERNAL_TOKEN 없음"
kubectl get secret vault-pg vault-db vault-env workspace-env
```

두 번째 명령에서 이미 있는 Secret 은 `DATA` 열이 보이고, 없는 Secret 은 `NotFound` 로 나옵니다. 이미 있는 `vault-pg`, `vault-db`, `vault-env` 는 아래 명령을 다시 실행하지 않습니다(2.6절).

### 2.2 `vault-pg` 와 `vault-db`

비밀번호는 셸 변수에만 두고, 같은 변수로 `vault-db` 의 `DATABASE_URL` 을 만듭니다. 두 Secret 은 반드시 같은 셸에서 이어서 만듭니다.

```bash
VAULT_PG_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(16))')
kubectl create secret generic vault-pg \
  --from-literal=POSTGRES_PASSWORD="$VAULT_PG_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
kubectl create secret generic vault-db \
  --from-literal=DATABASE_URL="postgresql://vault:${VAULT_PG_PASSWORD}@vault-postgres:5432/vault?sslmode=disable" --dry-run=client -o yaml | kubectl apply -f -
unset VAULT_PG_PASSWORD
```

### 2.3 `vault-env`

`VAULT_KEY` 는 볼트 항목을 봉인하는 32바이트 키의 표준 base64 입니다(vault/README.md).

```bash
VAULT_KEY=$(python3 -c 'import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())')
kubectl create secret generic vault-env \
  --from-literal=VAULT_KEY="$VAULT_KEY" --dry-run=client -o yaml | kubectl apply -f -
unset VAULT_KEY
```

**백업 경고:** `VAULT_KEY` 를 잃으면 볼트에 저장된 모든 항목을 다시는 열 수 없습니다. Secret 을 만든 직후 오프라인 사본을 하나 남깁니다. 아래 명령은 값을 화면에 내지 않고 권한 600 파일로 씁니다. 사람이 이 파일을 비밀번호 관리자나 USB 같은 오프라인 저장소로 옮긴 뒤 호스트에서 지웁니다. 이 파일은 Coding Agent 에게 읽히지 않습니다.

```bash
(umask 077; kubectl get secret vault-env -o jsonpath='{.data.VAULT_KEY}' | base64 -d > ~/vault-key.backup)
ls -l ~/vault-key.backup
rm ~/vault-key.backup
```

`rm` 은 오프라인 저장소로 옮긴 것을 확인한 다음에 실행합니다.

### 2.4 `workspace-env`

중계와 워크스페이스 관리자가 함께 읽는 `WORKSPACE_PROVISION_TOKEN` 입니다. Stage B 에서 쓰지만 Stage A 때 같이 만듭니다.

```bash
WORKSPACE_PROVISION_TOKEN=$(python3 -c 'import secrets;print(secrets.token_hex(32))')
kubectl create secret generic workspace-env \
  --from-literal=WORKSPACE_PROVISION_TOKEN="$WORKSPACE_PROVISION_TOKEN" --dry-run=client -o yaml | kubectl apply -f -
unset WORKSPACE_PROVISION_TOKEN
```

### 2.5 만들어졌는지 확인

```bash
kubectl get secret vault-pg vault-db vault-env workspace-env
```

네 줄 모두 `DATA` 가 `1` 이면 됩니다.

### 2.6 다시 실행할 때

`--dry-run=client -o yaml | kubectl apply -f -` 형식이라 명령 자체는 몇 번 실행해도 오류가 나지 않습니다. 하지만 실행할 때마다 **새 값**을 만들어 덮어씁니다.

- `vault-pg`, `vault-db`: Postgres 는 처음 데이터 디렉터리를 만들 때만 `POSTGRES_PASSWORD` 를 씁니다. 나중에 바꾸면 PVC 안의 비밀번호와 `vault-db` 가 어긋나 볼트가 DB 에 접속하지 못합니다.
- `vault-env`: 새 `VAULT_KEY` 로는 기존 항목을 열지 못합니다.

그래서 처음 만든 뒤에는 `vault-pg`, `vault-db`, `vault-env` 를 다시 실행하지 않습니다. 볼트를 초기화하기로 한 경우에만 다시 실행하고, 그때는 `kubectl delete statefulset vault-postgres` 와 `kubectl delete pvc data-vault-postgres-0` 으로 데이터도 함께 지웁니다. `workspace-env` 는 다시 만들어도 데이터가 없어지지 않지만, 다시 만든 뒤 `kubectl rollout restart deploy/computer deploy/workspace` 로 두 Pod 가 같은 값을 읽게 합니다.

## 3. 서버 dry-run

push 전에 클러스터의 admission 이 매니페스트를 받아 주는지 확인합니다. 내 Mac 의 레포 루트에서 1장의 `campus` 함수로 실행합니다. 아무것도 만들지 않습니다.

```bash
campus kubectl apply --dry-run=server -f - < k8s/vault-postgres.yaml
for svc in account chat computer harness vault; do sed -E 's#image: [A-Z_]+_IMAGE#image: busybox:1.36#' "$svc/deploy/deployment.yaml" | campus kubectl apply --dry-run=server -f -; done
```

Stage B 에서는 워크스페이스 매니페스트도 같은 방법으로 확인합니다.

```bash
campus kubectl apply --dry-run=server -f - < k8s/workspace-service.yaml
sed 's#image: WORKSPACE_IMAGE#image: busybox:1.36#' computer/deploy/workspace-deployment.yaml | campus kubectl apply --dry-run=server -f -
```

각 줄이 `... (server dry run)` 으로 끝나면 됩니다. 경고(`Warning:`)가 나오면 그대로 기록합니다.

자원 한도는 레포에서 먼저 확인합니다. 롤링 배포 중 새 Pod 가 하나 더 뜨는 몫(RollingUpdate 인 `app`)까지 더해 한도(limits CPU 4·Memory 8Gi, requests CPU 3.5·Memory 6Gi) 안이어야 종료 코드 0 입니다.

```bash
uv run -q --with pyyaml python tools/check_quota.py
```

## 4. push

push 는 배포입니다. 사용자의 허락을 받은 뒤에만 합니다. 내 Mac 의 `integ/all` 작업 트리에서 실행합니다.

먼저 지금 `origin/main` 의 SHA 를 기록합니다. 되돌릴 때(6장) 이 값이 기준입니다.

```bash
cd /Users/hyeokx/Projects/Pre-SKALA/wt/integ-all
git fetch origin
BEFORE=$(git rev-parse origin/main)
echo "$BEFORE" >> /Users/hyeokx/Projects/Pre-SKALA/.omo/evidence/cluster-full-deploy/origin-main-before.txt
```

Stage A 는 todo 1-7 과 14 의 마지막 커밋까지, Stage B 는 `integ/all` 의 나머지입니다. 아래 `STAGE` 줄의 0 을 push 할 커밋 SHA 로 바꿉니다. fast-forward 가 아니면 push 하지 않고 `origin/main` 을 `integ/all` 에 merge 한 뒤 회귀 시험부터 다시 합니다.

```bash
STAGE=0000000000000000000000000000000000000000
git merge-base --is-ancestor origin/main "$STAGE" && echo "fast-forward 가능" || echo "fast-forward 아님: 멈춤"
git push origin "$STAGE:main"
gh run list --repo pre-skala-hack2026/team14 --limit 10
```

목록에 뜬 실행마다 끝날 때까지 봅니다. `배포 매니페스트 갱신` 단계의 push 가 `rejected` 면 다른 실행과 겹친 것이므로 한 번만 다시 돌립니다(TEAM_GUIDE.md 12장).

```bash
RUN_ID=0
gh run watch "$RUN_ID" --repo pre-skala-hack2026/team14 --exit-status
gh run rerun "$RUN_ID" --repo pre-skala-hack2026/team14 --failed
gh run view "$RUN_ID" --repo pre-skala-hack2026/team14 --log-failed
```

워크플로는 바뀐 폴더에 해당하는 것만 돕니다. Stage A 는 `deploy`(앱), `deploy-account`, `deploy-chat`, `deploy-computer`, `deploy-harness`, `deploy-vault` 중 바뀐 모듈의 워크플로가 돌고, 각각 새 이미지를 `k8s/` 의 매니페스트에 커밋합니다. `k8s/vault-postgres.yaml` 은 빌드 없이 Argo CD 가 바로 반영합니다. Stage B 는 `deploy-computer` 가 중계와 워크스페이스 이미지를 함께 만듭니다.

## 5. 배포 확인

Argo CD 가 반영하기까지 1-2분 걸립니다. 캠퍼스 호스트에서 확인합니다.

Stage A 에서 Ready 여야 하는 Pod 는 `app`, `account`, `harness`, `chat`, `vault`, `computer` 의 Pod 하나씩과 `vault-postgres-0` 입니다.

```bash
for app in app account harness chat vault computer; do kubectl wait --for=condition=Ready pod -l app=$app --timeout=600s; done
kubectl wait --for=condition=Ready pod/vault-postgres-0 --timeout=600s
kubectl get pods
kubectl get pvc
kubectl describe quota team-quota
```

Stage B 에서는 워크스페이스 Pod 가 더해집니다.

```bash
kubectl wait --for=condition=Ready pod -l app=workspace --timeout=600s
kubectl wait --for=condition=Ready pod -l app=computer --timeout=600s
kubectl describe quota team-quota
```

`describe quota` 의 `Used` 가 모든 줄에서 `Hard` 이하면 됩니다. Pod 가 Ready 가 되지 않으면 TEAM_GUIDE.md 12장 순서로 봅니다.

```bash
kubectl get events --sort-by=.lastTimestamp | tail -20
kubectl describe pod -l app=vault
kubectl logs deploy/vault --tail=50
```

이번 push 로 앱과 하네스 매니페스트도 바뀌므로 두 Pod 는 새로 뜨면서 `INTERNAL_TOKEN` 을 읽습니다. push 전에 이미 떠 있던 Pod 가 `account-env` 보다 오래됐고 이번에 다시 뜨지 않았다면 `kubectl rollout restart deploy/harness deploy/app` 을 실행합니다.

## 6. 되돌리기

push 한 범위 전체를 되돌리는 커밋 하나를 만들어 `main` 에 push 합니다. `integ/all` 에는 merge 커밋이 있어 `git revert <범위>` 가 merge 커밋에서 멈추므로, 4장에서 기록한 `BEFORE` 의 트리를 그대로 되살립니다. 사이에 Actions 가 넣은 배포 커밋도 함께 되돌아가 옛 이미지로 돌아갑니다. 이것도 push 이므로 사용자에게 먼저 묻습니다.

```bash
cd /Users/hyeokx/Projects/Pre-SKALA/wt/integ-all
git fetch origin
BEFORE=$(tail -1 /Users/hyeokx/Projects/Pre-SKALA/.omo/evidence/cluster-full-deploy/origin-main-before.txt)
git log --oneline "$BEFORE..origin/main"
git switch -c rollback/cluster-full-deploy origin/main
git restore --source="$BEFORE" --staged --worktree -- .
git commit -m "revert: 클러스터 배포를 ${BEFORE} 상태로 되돌림"
git push origin HEAD:main
```

`git log` 에 다른 팀원의 커밋이 섞여 있으면 그 커밋도 되돌아가므로 push 전에 팀원과 정합니다. Secret 과 PVC `data-vault-postgres-0` 은 레포 밖이라 그대로 남습니다. 다시 배포할 때 2장을 반복하지 않습니다.

## 7. 시연 운영

- **기기마다 개발 로그인은 한 번만 하고 로그아웃하지 않습니다.** 개발 로그인(`POST /api/auth/dev`)은 할 때마다 새 사용자를 만듭니다(account/service/storage.py `sign_in`). 사용자마다 워크스페이스 자리를 하나씩 쓰고 자리는 5개뿐이라, 다시 로그인하면 자리가 금방 찹니다.
- 여섯 번째 사용자는 `503 workspace_full` 을 받습니다. 이때 시험용 자리를 비웁니다.
- QA 가 끝나면 시험용 사용자의 자리를 비웁니다. 관리자 API 는 클러스터 안에서만 열리고 `X-Provision-Token` 이 필요하므로 같은 토큰을 가진 중계 Pod 안에서 부릅니다. 토큰은 Pod 안의 환경변수에서만 읽고 출력하지 않습니다.

자리 목록을 봅니다.

```bash
kubectl exec deploy/computer -- python -c 'import os,urllib.request;r=urllib.request.Request("http://workspace:8100/seats",headers={"X-Provision-Token":os.environ["WORKSPACE_PROVISION_TOKEN"]});print(urllib.request.urlopen(r).read().decode())'
```

자리 하나를 비웁니다. `SEAT_USER_ID` 를 비울 사용자 id 로 바꿉니다.

```bash
kubectl exec deploy/computer -- env SEAT_USER_ID=u_0 python -c 'import os,urllib.request;r=urllib.request.Request("http://workspace:8100/seats/"+os.environ["SEAT_USER_ID"],method="DELETE",headers={"X-Provision-Token":os.environ["WORKSPACE_PROVISION_TOKEN"]});print(urllib.request.urlopen(r).status)'
```

`2xx` 상태 코드가 나오면 비워진 것입니다. 없는 사용자면 `HTTPError` 가 납니다. 자원 사용량은 아래로 봅니다.

```bash
kubectl top pod
kubectl describe quota team-quota
```

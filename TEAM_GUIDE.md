# Pre-SKALA 해커톤 team14 팀 가이드

> 이 문서에는 키와 비밀번호가 없습니다. DB 비밀번호는 팀 Namespace 의 Secret 에 들어 있고, OpenAI API 키는 팀별 Discord 채널로 전달됩니다(10장). 포털에서 받은 kubeconfig 는 팀 안에서만 사용하고 GitHub 레포, 슬랙, 노트에 붙여 넣지 않습니다. 배포에는 AWS 키와 GitHub Secret 이 필요하지 않습니다.

## 1. 우리 팀 환경

| 항목 | 값 |
| --- | --- |
| 팀 | team14 (Namespace `psh-14`) |
| 포털 | https://hack2026.pre-skala.com (Google 계정 로그인. 팀 가이드, kubeconfig) |
| GitHub 레포 | https://github.com/pre-skala-hack2026/team14 (팀원 Write 권한, **11월 28일(토) 09:00 부터**) |
| 서비스 주소 | https://hack2026-team14.pre-skala.com |
| Kubernetes Namespace | `psh-14` (클러스터 `pre-skala`, 리전 `ap-northeast-2`) |
| 팀 전용 Node | 1대 (4 vCPU, 8 GiB). 우리 팀 Pod 는 이 Node 에서만 실행되고 다른 팀과 공유하지 않습니다 |
| 자원 한도 | requests 합계 CPU 3.5 vCPU·Memory 6Gi, limits 합계 CPU 4 vCPU·Memory 8Gi, Pod 40개 |
| 컨테이너 이미지 레지스트리 (ECR) | `881490135253.dkr.ecr.ap-northeast-2.amazonaws.com/psh-14` |
| DB (PostgreSQL 17 + pgvector) | DB `psh_14`, 계정 `psh_14`, Secret `rds-credentials` |
| 파일 스토리지 (S3) | 버킷 `pre-skala-hack-psh-14-881490135253`, ServiceAccount `s3-access` |
| LLM (OpenAI API) | 팀 전용 키를 **팀별 Discord 채널**로 받아 Secret `openai-credentials` (`OPENAI_API_KEY`) 로 등록 |
| 공유 디스크 (EFS, RWX) | PVC `team-efs` (여러 Pod 가 동시에 마운트) |
| 블록 디스크 (EBS, RWO) | PVC `team-data` 20Gi (40Gi 까지 확장 가능) |

서비스 주소, 포털, 클러스터 API 는 **판교캠퍼스 네트워크에서만** 접속됩니다. 휴대폰 LTE·5G 나 집 인터넷에서는 403 이나 연결 시간 초과가 발생합니다.

## 2. 시작 전 준비

### 계정

| 무엇 | 어디에 사용하나 | 준비 방법 |
| --- | --- | --- |
| GitHub 계정 | 레포 clone·push, Actions 실행 결과 확인 | 운영진에게 알린 이메일로 GitHub 조직 `pre-skala-hack2026` 초대 메일이 발송됩니다. 메일의 **Join** 을 눌러 수락합니다 |
| Discord | 팀별 채널에서 OpenAI API 키 수령, 운영진 공지 | 운영진이 안내한 서버에 들어가 우리 팀 채널을 확인합니다 |
| Google 계정 | 포털 로그인 (팀 가이드, kubeconfig 받기) | 운영진에게 알린 Gmail 주소로 로그인합니다. 다른 주소로 로그인하면 “등록되지 않은 계정”으로 나옵니다 |

### 설치할 도구

| 도구 | 용도 | macOS | Windows (PowerShell) | 설치 확인 |
| --- | --- | --- | --- | --- |
| git | 레포 clone·commit·push | `brew install git` | `winget install -e --id Git.Git` | `git --version` 이 버전을 출력합니다 |
| kubectl | 클러스터의 Pod·로그·이벤트 조회 | `brew install kubectl` | `winget install -e --id Kubernetes.kubectl` | `kubectl version --client` 가 Client Version 을 출력합니다 |
| Docker Desktop (선택) | 내 PC 에서 이미지 빌드·실행 확인 | Docker 공식 사이트에서 설치 | Docker 공식 사이트에서 설치 | `docker version` |

이미지 빌드와 배포는 GitHub Actions 가 담당하고, Docker 는 내 PC 에서 미리 확인할 때만 필요합니다.

## 3. 첫 배포까지 따라 하기

레포가 열리는 11월 28일(토) 09:00 이후에 1번부터 차례로 진행합니다. 레포에는 운영진이 스타터를 미리 올려 두었고, 예제 앱이 이미 `https://hack2026-team14.pre-skala.com` 에 배포되어 있습니다.

| 순서 | 할 일 (명령) | 보여야 하는 결과 | 다르면 확인할 것 |
| --- | --- | --- | --- |
| 1 | 초대 메일의 **Join** 수락 | https://github.com/pre-skala-hack2026/team14 이 열립니다 | 09:00 전이면 레포가 보이지 않습니다. 09:00 뒤에도 404 면 초대를 수락했는지 봅니다 |
| 2 | 포털 https://hack2026.pre-skala.com 에 Google 계정으로 로그인 | 상단 메뉴에 **가이드** 가 보입니다 | “등록되지 않은 계정”이면 운영진에게 이메일 주소를 확인합니다 |
| 3 | `git clone https://github.com/pre-skala-hack2026/team14.git` 후 `cd team14` | 폴더에 `app/`, `k8s/`, `Dockerfile` 이 있습니다 | `Repository not found` 면 1번을 다시 확인합니다 |
| 4 | 포털 팀 가이드의 **kubeconfig 받기** 로 `psh-14.kubeconfig` 를 받습니다 | 파일이 내려 받아집니다 | 캠퍼스 네트워크인지 확인합니다 |
| 5 | `export KUBECONFIG=$PWD/psh-14.kubeconfig` 후 `kubectl get pods` | `app-` 으로 시작하는 Pod 하나가 `1/1 Running` | `Unauthorized` 면 4번을 다시 합니다. 시간 초과면 캠퍼스 밖입니다 |
| 6 | 팀 Discord 채널의 OpenAI API 키를 Secret 으로 등록 (10장 「클러스터에 등록」) | `kubectl get secret openai-credentials` 의 DATA 가 1 | `Forbidden` 이면 `KUBECONFIG` 가 우리 팀 파일인지 봅니다 |
| 7 | `curl https://hack2026-team14.pre-skala.com/` | `{"team":"psh-14","message":"hello from hack2026-team14.pre-skala.com"}` | 403 이면 캠퍼스 밖입니다 |
| 8 | `app/main.py` 의 `"message"` 문구를 바꾸고 commit·push | GitHub **Actions** 탭에 `build-and-deploy` 실행 항목이 추가됩니다 | push 가 `rejected` 면 `git pull --rebase` 뒤 다시 push 합니다 |
| 9 | Actions 실행이 초록색이 될 때까지 기다립니다 (보통 1~2분) | 실행 항목과 모든 단계에 초록 체크가 표시됩니다 | 실패한 단계 이름으로 12장 문제 해결 표를 찾습니다 |
| 10 | 1~2분 뒤 `curl https://hack2026-team14.pre-skala.com/` | 8번에서 바꾼 문구가 나옵니다 | `kubectl get pods` 로 새 Pod 가 `Running` 인지 봅니다 |

Windows PowerShell 에서는 5번을 `$env:KUBECONFIG="$PWD\psh-14.kubeconfig"` 로 입력합니다.

8번 명령은 다음과 같습니다.

```bash
git add app/main.py
git commit -m "첫 배포 확인"
git pull --rebase
git push
```

`git pull --rebase` 를 먼저 실행하는 이유는 Actions 가 배포할 때마다 `k8s/deployment.yaml` 에 커밋을 하나 남기기 때문입니다. 이 커밋을 받지 않고 push 하면 `rejected` 가 발생합니다.

## 4. 배포 흐름

```
  Developer PC
      |  git push (main branch)
      v
  GitHub repo  pre-skala-hack2026/team14
      |  triggers .github/workflows/deploy.yaml
      v
  GitHub Actions (ubuntu-latest)
      |  1. checkout
      |  2. ECR login          <- GitHub OIDC -> IAM Role (no AWS key)
      |  3. build & push       -> ECR  psh-14:app-<commit 7>
      |  4. commit image tag   -> k8s/deployment.yaml  [skip ci]
      v
  GitHub repo  pre-skala-hack2026/team14  (k8s/)
      ^  Argo CD in cluster pulls every 90s (no inbound access to the cluster)
      |
  EKS cluster  namespace psh-14
      Deployment app   <- pulls image from ECR
      Service    app   (80 -> 8080)
      Ingress    app   (host hack2026-team14.pre-skala.com)
      ^
      |
  NLB (TLS *.pre-skala.com) -> ingress-nginx
      ^
      |
  User  https://hack2026-team14.pre-skala.com
```

1. `main` 브랜치에 push 하면 `.github/workflows/deploy.yaml` 이 실행됩니다.
2. Actions 는 **GitHub OIDC** 로 팀 전용 IAM Role 을 받아 ECR 에 로그인합니다. AWS 액세스 키는 사용하지 않습니다.
3. 이미지를 `linux/amd64` 로 빌드해 `psh-14:app-<커밋 앞 7자리>` 태그로 ECR 에 올립니다.
4. `k8s/deployment.yaml` 의 `image:` 줄을 방금 올린 이미지로 바꿔 `main` 에 커밋합니다. 커밋 메시지에 `[skip ci]` 가 포함되어 Actions 가 다시 실행되지 않습니다.
5. 클러스터 안의 **Argo CD** 가 레포의 `k8s/` 를 90초마다 읽어 Namespace `psh-14` 에 반영합니다. Node 가 ECR 에서 이미지를 받아 새 Pod 를 실행하고, 새 Pod 의 readinessProbe 가 통과하면 옛 Pod 가 종료됩니다.
6. `https://hack2026-team14.pre-skala.com` 요청은 NLB 에서 TLS 가 해제된 뒤 ingress-nginx 를 거쳐 Service `app` 의 80 포트, Pod 의 8080 포트로 전달됩니다. 인증서(`*.pre-skala.com`)는 NLB 에 이미 연결돼 있어서 Ingress 에 `tls:` 를 넣지 않습니다.

### Actions 단계별 역할

| 단계 이름 | 역할 | 실패하면 |
| --- | --- | --- |
| `Checkout` | 레포 코드를 Actions 러너로 가져옵니다 | GitHub 장애 공지를 확인합니다 |
| `AWS 자격 증명 (GitHub OIDC · ECR push 전용 Role)` | GitHub 가 발급한 OIDC Token 으로 팀 IAM Role 을 받습니다 | 11월 28일(토) 09:00 전이거나, 이 레포의 `main` 이 아닌 위치(fork, 다른 브랜치)에서 실행됐습니다 |
| `ECR 로그인` | 받은 Role 로 ECR 에 로그인합니다 | 앞 단계가 실패했으면 함께 실패합니다 |
| `이미지 이름` | `레지스트리/psh-14:app-커밋7자리` 형식의 이름을 정합니다 | 실행 링크를 운영진에게 보냅니다 |
| `Docker Buildx` | 빌드 도구를 준비합니다 | **Re-run** 을 누르고, 다시 실패하면 실행 링크를 운영진에게 보냅니다 |
| `이미지 빌드 · push (빌드 캐시 사용)` | `Dockerfile` 로 이미지를 만들어 ECR 에 올립니다. 이전 빌드 캐시를 다시 사용해 두 번째부터 빨라집니다 | 로그에서 `pip install`·`npm install` 오류나 `Dockerfile` 경로 오류를 찾습니다 |
| `배포 매니페스트 갱신` | `k8s/deployment.yaml` 의 `image:` 줄을 새 이미지로 바꿔 커밋·push 합니다 | `바꿀 image 줄이 없음`, push `rejected` 는 12장 문제 해결 표를 봅니다 |

## 5. 스타터 레포 구성

```
team14/
├── .github/workflows/deploy.yaml   빌드 → ECR push → k8s/ 이미지 태그 커밋
├── Dockerfile                      python:3.12-slim, UID 10001 로 실행
├── .dockerignore                   이미지에 넣지 않을 파일 (.git, k8s, *.md 등)
├── app/main.py                     FastAPI 예제 (/, /healthz, /db)
├── app/requirements.txt            앱이 사용하는 패키지 (fastapi, uvicorn, psycopg, boto3)
├── k8s/
│   ├── deployment.yaml             이미지, 환경변수, 자원, probe
│   ├── service.yaml                80 → 8080
│   └── ingress.yaml                host: hack2026-team14.pre-skala.com
├── hackathon/scenarios.yaml        기능 호출 예시 (선택)
├── tests/                          pytest 예제 (/healthz, / 응답 확인)
├── requirements-dev.txt            테스트용 패키지 (pytest, httpx)
└── README.md
```

`main` 에 있는 운영진의 첫 커밋과 Actions 의 `deploy: app-… [skip ci]` 커밋은 지우지 않습니다.

스타터는 Python(FastAPI) 이지만 다른 언어로 바꿔도 됩니다. Node·Java·Go 등으로 바꿀 때는 `Dockerfile` 만 그 언어에 맞게 새로 작성하고, 컨테이너가 **8080 포트**에서 요청을 받고 `/healthz` 에 200 을 돌려주게 만듭니다. 포트나 헬스 체크 경로를 바꾸면 `k8s/deployment.yaml` 의 `containerPort`·probe 와 `k8s/service.yaml` 의 `targetPort` 도 같이 바꿉니다.

### `k8s/deployment.yaml` 항목

| 항목 | 값 | 의미 |
| --- | --- | --- |
| `serviceAccountName` | `s3-access` | 팀 S3 버킷 권한(IRSA). 코드에 AWS 키 없이 S3 를 사용합니다 |
| `securityContext.runAsUser` | `10001` | root 가 아닌 사용자로 실행합니다. `Dockerfile` 의 `USER 10001` 과 맞춥니다 |
| `image` | `IMAGE_URI` → Actions 가 ECR 주소로 바꿈 | 이 줄의 형식(`image: …` 한 줄)을 유지합니다. 바꾸면 배포 매니페스트 갱신 단계가 실패합니다 |
| `containerPort` | `8080` | 앱이 요청을 받는 포트 |
| `envFrom` | `rds-credentials`, `s3-config`, `openai-credentials` | DB 접속 정보, S3 버킷 이름·리전, OpenAI 키를 환경변수로 넣습니다. `openai-credentials` 는 팀이 등록하기 전에는 없어도 Pod 가 실행된다(`optional: true`) |
| `resources.requests` | CPU 250m, Memory 512Mi | Pod 를 Node 에 배치할 때 기준이 되는 값. 합계가 자원 한도 안이어야 합니다 |
| `resources.limits` | CPU 1, Memory 1Gi | 이 값을 넘는 Memory 를 사용하면 컨테이너가 재시작된다(OOMKilled) |
| `readinessProbe` | `GET /healthz` 5초마다 | 통과해야 요청을 받습니다. 실패하면 브라우저에 503 이 발생합니다 |
| `livenessProbe` | `GET /healthz` 10초마다 | 계속 실패하면 컨테이너를 재시작합니다 |

## 6. 배포 권한

팀이 따로 등록할 키나 Secret 없이, 운영진이 미리 연결해 둔 아래 권한으로 배포됩니다.

| 단계 | 사용하는 권한 | 범위 |
| --- | --- | --- |
| ECR push | GitHub OIDC → 팀 전용 IAM Role (AWS 키 없음) | `pre-skala-hack2026/team14` 레포의 `main` 브랜치에서 실행된 Actions 만 |
| 클러스터 배포 | 클러스터 안 Argo CD 가 레포를 읽어 반영 (클러스터를 외부에 열지 않음) | `pre-skala-hack2026/team14` 의 `main` 브랜치 `k8s/` → Namespace `psh-14` 만 |

- CI/CD 는 **11월 28일(토) 09:00 부터** 동작합니다. 그 전에 Actions 를 실행하면 `AWS 자격 증명` 단계가 `Not authorized` 로 실패하며, 이는 정상입니다.
- Actions 는 ECR 의 `psh-14`, `psh-14/*` 레포에만 push·pull 할 수 있고 다른 AWS 자원에는 접근하지 못합니다.
- Argo CD 는 레포의 `k8s/` 를 Namespace `psh-14` 에만 반영합니다. 레포로 만들 수 있는 리소스는 Deployment, StatefulSet, Service, ConfigMap, PersistentVolumeClaim, Ingress, Job, CronJob, HorizontalPodAutoscaler, PodDisruptionBudget 입니다.
- Secret 은 레포에 넣지 않고 `kubectl create secret` 으로 만듭니다.
- `k8s/` 에는 일반 YAML 만 둡니다. Kustomize·Helm 은 사용하지 않습니다. Argo CD 는 `k8s/` 바로 아래 파일만 읽습니다. 하위 폴더의 YAML 은 반영되지 않습니다.
- **레포가 기준입니다.** `kubectl` 로 직접 바꾼 Deployment·Service·Ingress 는 1~2분 안에 레포 내용으로 되돌아갑니다. 설정은 `k8s/` 를 수정해 push 합니다. `k8s/` 에서 지운 리소스는 클러스터에서도 삭제됩니다.

## 7. 코드 수정과 배포

코드를 수정한 뒤 `main` 에 push 합니다.

```bash
git add .
git commit -m "회의록 요약 기능 추가"
git pull --rebase
git push
```

GitHub 레포 **Actions** 탭에서 `build-and-deploy` 가 초록색이 되면 1~2분 안에 Argo CD 가 새 이미지로 배포합니다. 빌드 캐시를 사용해서 보통 1~2분이 걸리고, `Dockerfile` 이나 의존성 목록을 바꾼 첫 실행은 더 오래 걸립니다.

| push 한 것 | 일어나는 일 |
| --- | --- |
| 코드 (`app/`, `Dockerfile` 등) | Actions 가 이미지를 만들고, 1~2분 안에 Argo CD 가 반영 |
| `k8s/` 만 | Actions 는 실행되지 않고 Argo CD 가 바로 반영 (환경변수, replicas, Ingress 경로 등) |
| 문서만 (`*.md`, `docs/`, `hackathon/`) | 아무것도 실행되지 않음 |
| 짧은 간격으로 여러 번 | 진행 중이던 이전 실행은 취소되고 마지막 커밋만 배포 |

배포 결과는 다음 명령으로 확인합니다.

```bash
curl https://hack2026-team14.pre-skala.com/        # {"team":"psh-14","message":"hello from hack2026-team14.pre-skala.com"}
curl https://hack2026-team14.pre-skala.com/db      # {"postgres":"PostgreSQL 17...","pgvector":"0.8.2"}
kubectl get deploy app -o jsonpath='{.spec.template.spec.containers[0].image}'   # 지금 실행 중인 이미지 태그
```

코드 변경 없이 다시 배포하려면 Actions 탭에서 `build-and-deploy` 를 선택하고 **Run workflow** 를 누릅니다.

## 8. 내 PC 에서 클러스터 조회

클러스터 API 는 **판교캠퍼스 네트워크에서만** 접속됩니다. kubeconfig 의 Token 은 **24시간마다 만료**되고 매일 06시와 18시에 새로 발급됩니다. 포털 팀 가이드의 **kubeconfig 받기** 는 항상 최신 Token 을 줍니다. `Unauthorized` 가 나오면 다시 받습니다.

```bash
export KUBECONFIG=$PWD/psh-14.kubeconfig    # 포털에서 받은 최신 파일
kubectl get pods                           # 기본 Namespace 가 psh-14 로 설정돼 있다
kubectl logs deploy/app -f                 # 앱 로그를 계속 출력 (Ctrl+C 로 종료)
kubectl describe pod <Pod 이름>            # Pod 가 실행되지 않는 이유는 맨 아래 Events 에 나온다
kubectl get events --sort-by=.lastTimestamp | tail -20   # 최근 이벤트 20개
kubectl describe quota team-quota          # 자원 한도와 지금 사용량
```

이미지는 Actions 로만 ECR 에 올립니다. 내 PC 에서는 ECR 에 push 할 수 없고, `docker build`·`docker run` 으로 확인만 합니다. 클러스터 Node 가 x86_64 라서 Apple Silicon Mac 에서는 `docker build --platform linux/amd64 .` 로 빌드해 봅니다.

## 9. 서비스 분리 배포

frontend 와 backend 처럼 나누려면 ECR `psh-14` 하나에 `frontend-<sha>`, `backend-<sha>` 태그로 나눠 올립니다. workflow 에서 `이미지 빌드 · push` 와 `배포 매니페스트 갱신` 단계를 서비스마다 하나씩 두고, 단계마다 `APP_NAME`(태그 앞부분)과 빌드 `context`(폴더)를 바꿉니다. 서비스별 Deployment·Service 매니페스트는 모두 `k8s/` 바로 아래에 둡니다.

서비스별 ECR 레포가 필요하면 `psh-14/` 로 시작하는 이름으로 workflow 안에서 만듭니다.

```yaml
      - name: ECR 레포 준비
        run: |
          aws ecr describe-repositories --repository-names psh-14/frontend >/dev/null 2>&1 || \
            aws ecr create-repository --repository-name psh-14/frontend
```

Ingress 호스트는 `hack2026-team14.pre-skala.com` 하나뿐이므로 경로로 나눕니다.

```yaml
  rules:
    - host: hack2026-team14.pre-skala.com
      http:
        paths:
          - path: /api
            pathType: Prefix
            backend:
              service: { name: backend, port: { number: 80 } }
          - path: /
            pathType: Prefix
            backend:
              service: { name: frontend, port: { number: 80 } }
```

## 10. DB·S3·LLM·디스크 사용

### PostgreSQL (pgvector)

Secret `rds-credentials` 에 접속 정보가 들어 있고, 스타터 `deployment.yaml` 이 `envFrom` 으로 넣어 둡니다.

| 환경변수 | 값 |
| --- | --- |
| `DATABASE_URL` | `postgresql://psh_14:<비밀번호>@pre-skala-hackathon-pg.c90c2ii6yx10.ap-northeast-2.rds.amazonaws.com:5432/psh_14?sslmode=require` |
| `DB_HOST` | `pre-skala-hackathon-pg.c90c2ii6yx10.ap-northeast-2.rds.amazonaws.com` |
| `DB_NAME`, `DB_USER` | `psh_14` |
| `DB_PASSWORD` | Secret `rds-credentials` 에 있습니다 (값은 안내문에 적지 않습니다. 아래 `DBPW=...` 줄로 읽습니다) |

- pgvector 는 이미 설치돼 있습니다. `CREATE EXTENSION` 없이 `vector(1536)` 같은 컬럼을 바로 만듭니다.
- SSL 이 필수입니다. 연결 문자열을 직접 만들 때 `sslmode=require` 를 추가합니다.
- DB 는 클러스터 안에서만 접속됩니다. 내 PC 에서 SQL 을 실행하려면 임시 Pod 를 사용합니다.

```bash
DBPW=$(kubectl get secret rds-credentials -o jsonpath='{.data.DB_PASSWORD}' | base64 -d)
kubectl run psql -it --rm --restart=Never --image=postgres:17-alpine -- \
  psql "postgresql://psh_14:$DBPW@pre-skala-hackathon-pg.c90c2ii6yx10.ap-northeast-2.rds.amazonaws.com:5432/psh_14?sslmode=require"
```

`psql` 프롬프트에서 `\dt` 로 테이블 목록을 보고, `\q` 로 나오면 임시 Pod 도 삭제됩니다.

### S3

Pod 가 `serviceAccountName: s3-access` 로 실행되면 AWS SDK 가 자격 증명을 자동으로 받습니다. 버킷 이름은 ConfigMap `s3-config` 가 `S3_BUCKET` 환경변수로 넣어 둡니다. 키를 코드에 넣지 않습니다.

```python
import os, boto3
s3 = boto3.client("s3")                 # 자격 증명은 ServiceAccount 에서 자동으로 받는다
s3.put_object(Bucket=os.environ["S3_BUCKET"], Key="hello.txt", Body=b"hi")
```

### LLM (OpenAI API)

OpenAI API 키는 운영진이 **팀별 Discord 채널**로 전달합니다. 키는 팀마다 다르고, 팀이 받은 키를 클러스터의 Secret `openai-credentials` 로 등록합니다. 스타터 `deployment.yaml` 이 이 Secret 을 `envFrom` 으로 읽으므로 등록한 뒤 Pod 를 다시 시작하면 앱에서 `OPENAI_API_KEY` 환경변수로 보입니다.

**클러스터에 등록**

Coding Agent 가 실행되지 않는 별도 터미널에서 실행합니다. `read -rs` 는 붙여 넣은 키를 화면과 셸 history 에 남기지 않습니다.

```bash
export KUBECONFIG=$PWD/psh-14.kubeconfig
read -rs OPENAI_API_KEY        # Discord 에서 복사한 키를 붙여 넣고 Enter (화면에 표시되지 않는다)
kubectl create secret generic openai-credentials \
  --from-literal=OPENAI_API_KEY="$OPENAI_API_KEY" --dry-run=client -o yaml | kubectl apply -f -
kubectl rollout restart deploy/app
unset OPENAI_API_KEY           # 등록이 끝나면 이 터미널에서 지운다
```

`--dry-run=client -o yaml | kubectl apply -f -` 형식이라 처음 등록할 때와 키를 바꿀 때 같은 명령을 사용합니다. 마지막 줄의 `kubectl rollout restart` 를 실행해야 이미 실행 중인 Pod 가 새 키를 읽습니다.

Windows PowerShell 명령은 다음과 같고, `Read-Host` 로 입력한 값은 PowerShell history 에 남지 않습니다.

```powershell
$env:OPENAI_API_KEY = Read-Host "OpenAI API key"
kubectl create secret generic openai-credentials --from-literal=OPENAI_API_KEY=$env:OPENAI_API_KEY --dry-run=client -o yaml | kubectl apply -f -
kubectl rollout restart deploy/app
Remove-Item Env:OPENAI_API_KEY
```

등록됐는지는 키 값을 출력하지 않는 명령으로 확인합니다.

```bash
kubectl get secret openai-credentials                                                      # DATA 가 1 이면 등록됨
kubectl exec deploy/app -- sh -c 'test -n "$OPENAI_API_KEY" && echo 있음 || echo 없음'      # Pod 안에 들어갔는지
```

**코드에서 사용**

```python
from openai import OpenAI

client = OpenAI()                     # OPENAI_API_KEY 환경변수를 읽는다
r = client.chat.completions.create(
    model="<운영진이 안내한 모델>",
    messages=[{"role": "user", "content": "안녕하세요"}],
)
print(r.choices[0].message.content)
```

- `app/requirements.txt` 에 `openai` 를 추가합니다.
- 코드는 키를 환경변수에서만 읽습니다. 키 문자열을 코드, 설정 파일, 주석에 적지 않습니다.
- 브라우저(프런트엔드) 코드에서 OpenAI 를 직접 호출하지 않습니다. 브라우저로 전달된 키는 브라우저 개발자 도구의 Network 탭에서 그대로 보입니다. 프런트엔드는 팀 백엔드의 API 를 호출합니다.
- 사용할 수 있는 모델과 한도는 운영진 공지를 따릅니다. 한도를 넘으면 호출이 `429` 로 실패합니다.
- 모델 호출은 몇 초씩 걸리고 실패할 수 있습니다. 호출을 `try` 로 감싸 실패하면 사용자에게 오류 안내를 보여 줍니다.

**내 PC 에서 실행할 때**

앱을 실행할 터미널에서만 `read -rs OPENAI_API_KEY` 와 `export OPENAI_API_KEY` 로 넣고, 그 터미널에서 앱을 실행합니다. 레포 폴더 안에 `.env` 파일을 만들지 않습니다. Coding Agent 가 레포 폴더의 파일을 읽기 때문입니다.

**Coding Agent 에 키를 노출하지 않기**

Claude Code, Cursor, GitHub Copilot 같은 Coding Agent 와 브라우저의 AI 채팅 서비스는 대화 내용, 열어 둔 파일, 실행한 명령의 출력을 모델 서버로 보냅니다. 키가 그중 하나에 들어가면 팀 밖으로 나간 것과 같습니다.

| 하지 않는 것 | 대신 하는 것 |
| --- | --- |
| 키를 Agent 채팅창이나 프롬프트에 붙여 넣기 | Agent 에는 “`OPENAI_API_KEY` 환경변수에서 키를 읽는 코드로 작성해 달라”고만 요청합니다 |
| 레포 폴더에 `.env`·설정 파일로 키 저장 | 클러스터는 Secret, 내 PC 는 앱을 실행하는 터미널의 환경변수로만 둡니다 |
| 키를 넣어 둔 터미널에서 Agent 실행 | Agent 는 키가 없는 다른 터미널에서 실행합니다. Agent 는 실행한 터미널의 환경변수를 읽을 수 있습니다 |
| Agent 에게 `printenv`, `echo $OPENAI_API_KEY`, `kubectl get secret openai-credentials -o yaml` 실행 허용 | 확인은 위의 `있음`·`없음` 명령으로 합니다. Agent 가 이런 명령을 제안하면 승인하지 않습니다 |
| 키가 보이는 화면을 캡처해 Agent·슬랙에 올리기 | 캡처 전에 터미널과 Discord 창을 닫습니다 |

키가 Agent 대화, 레포, 다른 채널에 들어갔다면 바로 팀 Discord 채널에서 운영진에게 알립니다. 운영진이 키를 폐기하고 새 키를 보내면 위 등록 명령을 다시 실행합니다.

### 디스크

```yaml
containers:
  - name: app
    volumeMounts:
      - { name: shared, mountPath: /shared }   # EFS: 여러 Pod 가 함께 사용하는 파일
      - { name: data,   mountPath: /data }     # EBS: Pod 하나 전용 (벡터 DB 파일 등)
volumes:
  - { name: shared, persistentVolumeClaim: { claimName: team-efs } }
  - { name: data,   persistentVolumeClaim: { claimName: team-data } }
```

`team-data` 는 한 번에 Pod 하나만 마운트할 수 있습니다. 이 볼륨을 사용하는 Deployment 는 `replicas: 1` 과 `strategy: { type: Recreate }` 로 둡니다. Recreate 가 아니면 배포할 때 새 Pod 가 옛 Pod 의 볼륨을 기다리며 멈춥니다.

## 11. 지켜야 할 규칙

- **자원 한도:** 모든 컨테이너의 requests·limits 합이 한도(requests CPU 3.5·Memory 6Gi, limits CPU 4·Memory 8Gi)를 넘으면 Pod 가 생성되지 않습니다. 롤링 배포 중에는 새 Pod 와 옛 Pod 가 잠시 함께 실행되기 때문에 여유를 남깁니다.
- **Ingress 호스트:** `hack2026-team14.pre-skala.com` 만 사용할 수 있고, `ingressClassName` 은 `nginx-hack` 이어야 합니다. 다르면 생성이 거부됩니다. 접근 제어용 annotation(`whitelist-source-range`, snippet 등)도 거부됩니다.
- **외부 노출:** Ingress 를 사용합니다. NodePort 는 차단돼 있습니다.
- **보안 설정:** privileged 컨테이너, hostPath, hostNetwork 는 거부됩니다. root 로 실행하면 경고가 표시됩니다. 스타터처럼 UID 를 지정합니다.
- **비밀 정보:** DB 비밀번호, OpenAI 키, kubeconfig 는 레포, GitHub, Coding Agent 에 넣지 않습니다 (10장 「Coding Agent 에 키를 노출하지 않기」). 노출됐다면 바로 운영진에게 알립니다. 운영진이 새 값으로 교체합니다.
- **업로드 크기:** 서비스로 보내는 요청 본문은 100 MB 까지 받습니다.

## 12. 문제 해결

| 증상 | 원인과 조치 |
| --- | --- |
| GitHub 레포가 보이지 않음 | 초대 메일의 **Join** 을 눌렀는지, 11월 28일(토) 09:00 전인지 확인합니다. 둘 다 아니면 운영진에게 알립니다 |
| 11월 28일(토) 09:00 전 Actions 실패 (`Not authorized`) | 시작 전이라 정상입니다. 시작 뒤 Actions 탭에서 **Re-run** 을 누릅니다 |
| 시작 뒤에도 `AWS 자격 증명` 단계 `Not authorized to perform sts:AssumeRoleWithWebIdentity` | `pre-skala-hack2026/team14` 레포의 `main` 브랜치에서 실행됐는지 확인합니다 (fork·다른 브랜치는 거부). 맞는데도 실패하면 운영진에게 알립니다 |
| `Credentials could not be loaded` | `deploy.yaml` 의 `permissions: id-token: write` 를 지우지 않았는지 확인합니다 |
| 이미지 push 에서 `denied`, `not authorized` | ECR 이미지 이름이 `psh-14` 또는 `psh-14/...` 인지 확인합니다 |
| 내 `git push` 가 `rejected` | Actions 의 배포 커밋 때문입니다. `git pull --rebase` 뒤 다시 push 합니다 |
| `배포 매니페스트 갱신` 단계 `바꿀 image 줄이 없음` | `k8s/deployment.yaml` 의 `image:` 가 `IMAGE_URI` 또는 `881490135253.dkr.ecr.ap-northeast-2.amazonaws.com/psh-14:app-…` 형식의 한 줄인지 확인합니다 |
| `배포 매니페스트 갱신` 단계 push `rejected` | 다른 팀원의 push 와 겹쳤습니다. Actions 탭에서 **Re-run** 을 누릅니다 |
| Actions 는 초록인데 Pod 가 그대로 | 2분 기다린 뒤 `kubectl get deploy app -o jsonpath='{.spec.template.spec.containers[0].image}'` 로 실행 중인 이미지를 봅니다. 그래도 옛 이미지면 운영진에게 알립니다 (Argo CD 동기화 확인) |
| `kubectl` 로 바꾼 설정이 되돌아감 | 레포의 `k8s/` 가 기준이라 정상입니다. `k8s/` 를 수정해 push 합니다 |
| `k8s/` 를 수정했는데 반영되지 않음 | 하위 폴더에 넣었거나, Kustomize·Helm 파일이나 Secret 을 레포에 넣었는지 확인합니다 (6장) |
| `kubectl` 이 `Unauthorized` | Token 만료(24시간). 포털 팀 가이드에서 kubeconfig 를 다시 받습니다 |
| `kubectl` 연결 시간 초과, 브라우저 403 | 캠퍼스 밖 네트워크입니다. 클러스터와 서비스 주소는 판교캠퍼스에서만 접속됩니다 |
| 새 Pod 가 실행되지 않음 | `kubectl get pods`, `kubectl describe pod <이름>`, `kubectl logs <이름>` 순서로 봅니다 |
| Pod `ImagePullBackOff` | 이미지 태그 오타이거나, 이미지가 arm64 로 빌 드됐습니다 (`--platform linux/amd64`) |
| Pod `CrashLoopBackOff` | `kubectl logs <이름> --previous` 로 직전 실행의 앱 오류를 봅니다 |
| Pod `OOMKilled` | Memory 가 limits 를 넘었습니다. `resources.limits.memory` 를 늘리거나 사용량을 줄입니다 |
| `exceeded quota` | requests·limits 나 replicas 를 줄입니다. `kubectl describe quota team-quota` 로 사용량을 봅니다 |
| Pod `Pending` | `kubectl describe pod` 의 Events 를 봅니다. CPU·Memory 부족이면 replicas 나 requests 를 줄입니다. `didn't match Pod's node affinity/selector` 면 팀 Node 가 꺼져 있으니 운영진에게 알립니다 |
| 브라우저 404 | Ingress 의 `host`, `ingressClassName: nginx-hack`, Service 이름을 확인합니다 |
| 브라우저 503 | Service 의 selector 와 Pod label 이 다르거나 readinessProbe 가 실패합니다 |
| 브라우저 413 | 요청 본문(업로드)이 100 MB 를 넘었습니다 |
| 앱에서 OpenAI 호출이 `401`, 또는 `OPENAI_API_KEY` 없음 오류 | `kubectl get secret openai-credentials` 로 등록 여부를 봅니다. `NotFound` 면 10장 「클러스터에 등록」을 실행합니다. 등록 뒤 `kubectl rollout restart deploy/app` 을 실행했는지 확인합니다 |
| Secret 을 파일로 마운트했는데 키를 읽지 못함 | 볼륨이 `optional: true` 면 Secret 이 없어도 Pod 는 실행되고 파일만 비어 있습니다. `kubectl exec deploy/app -- ls -l <마운트 경로>` 로 `OPENAI_API_KEY` 파일이 있는지 봅니다. 없으면 Secret 을 등록하고 `rollout restart` 합니다 |
| `/db` 오류 | `kubectl exec deploy/app -- printenv DB_HOST` 로 Secret 이 들어갔는지 확인합니다 |

해결되지 않으면 Actions 실행 링크와 `kubectl get events --sort-by=.lastTimestamp | tail -20` 결과를 운영진이나 멘토에게 보냅니다.

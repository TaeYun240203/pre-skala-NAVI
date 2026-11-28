# psh-14 해커톤 스타터

`main` 브랜치에 push 하면 GitHub Actions 가 이미지를 빌드해 ECR(`psh-14`)에 올리고 `k8s/deployment.yaml` 의 이미지 태그를 커밋한다.
클러스터 안의 Argo CD 가 이 레포의 `k8s/` 를 네임스페이스 `psh-14` 에 1~2분 안에 반영한다. 서비스 주소: https://hack2026-team14.pre-skala.com (판교캠퍼스에서만)

AWS 키·kubeconfig·GitHub Secret 은 필요 없다 (ECR push 는 GitHub OIDC). 팀 안내문 참고.
클러스터 Secret 만들기, push, 확인, 되돌리기 순서: [docs/cluster-runbook.md](docs/cluster-runbook.md)

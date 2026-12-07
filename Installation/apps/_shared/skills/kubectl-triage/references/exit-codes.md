# Container exit codes

| Code | Meaning | Usual cause |
|---|---|---|
| 0 | Clean exit | A one-shot process in a Deployment — it should be a Job |
| 1 | Generic application error | Read the logs; usually config or a failed dependency |
| 2 | Shell misuse / bad CLI args | Wrong `command`/`args` in the pod spec |
| 126 | Command found but not executable | Missing `+x` on an entrypoint script |
| 127 | Command not found | Wrong path in `command`, or a distroless image with no shell |
| 128+n | Killed by signal n | See below |
| 137 | SIGKILL (128+9) | **OOMKilled**, or a failed `terminationGracePeriodSeconds` |
| 139 | SIGSEGV (128+11) | Segfault — native crash, often an arch mismatch (arm64 vs amd64) |
| 143 | SIGTERM (128+15) | Normal shutdown during a rollout or eviction |

## Confirming an OOMKill

Exit 137 alone is not proof — it just means SIGKILL. Confirm with the reason:

```
kubectl get pod <pod> -n <ns> -o jsonpath='{.status.containerStatuses[*].lastState.terminated.reason}'
```

`OOMKilled` there is definitive. Then compare the limit against real usage:

```
kubectl get pod <pod> -n <ns> -o jsonpath='{.spec.containers[*].resources}'
kubectl top pod <pod> -n <ns>
```

`kubectl top` needs metrics-server; if it is absent, take peak RSS from the
application's own logs or monitoring instead.

## Arch mismatch

Exit 139 immediately at startup, with no application logs at all, on a mixed
cluster usually means the image was built for the wrong architecture:

```
kubectl get nodes -o custom-columns=NAME:.metadata.name,ARCH:.status.nodeInfo.architecture
```

# 4tExecutive Helm chart

Deploys 4tExecutive to Kubernetes in one command. Built for GKE (Standard or Autopilot) and the
cluster that [gatecrest-labs/terraform-scripts](https://github.com/gatecrest-labs/terraform-scripts)
builds, and works on any cluster. It creates the same objects as that repository's Terraform
(`modules/app`), so use one or the other for this app, not both.

What it creates: a ConfigMap of settings, a data disk (PersistentVolumeClaim), one pod, a
ClusterIP Service, a NetworkPolicy and, if you turn it on, an Ingress. It does **not** create the
Secret: you make that yourself, so no password or key is ever in a values file or in Helm's
release history.

## Install

You need `kubectl` signed in to the cluster, Helm 3, and an image. Build and push the image with
`scripts/build-push.sh 4texecutive <branch or tag> <registry>` from terraform-scripts; it prints the tag.

```bash
helm install 4texecutive charts/4texecutive --namespace 4texecutive --create-namespace \
  --set image.repository=<registry>/4texecutive --set image.tag=<tag>
```

Then follow the notes Helm prints: create the secret (`SECRET_KEY`), and open the app with
`kubectl port-forward`.

## Settings

Every setting is in [values.yaml](values.yaml), with a comment. The ones you are most likely to
change:

| Setting | What it does |
|---|---|
| `image.repository`, `image.tag` | The image to run. Required. |
| `persistence.storageClass` | Disk class. Use `gatecrest-retain` on the terraform-scripts platform. |
| `persistence.volumeName` | Reattach a disk kept from an earlier install or from Terraform. |
| `ingress.enabled`, `ingress.host` | Serve the app through Traefik on an internal host name. |
| `env` | Other non-secret settings, as name: value. |
| `configFiles.caCertificate.content` | Your CA certificate, with `--set-file`; also set `env.REQUESTS_CA_BUNDLE=/app/ca.pem`. |
| `hostAliases` | Lets the dashboard reach the other apps by host name inside the cluster. |

For anything longer than one line, put the settings in your own file and add `-f my-values.yaml`.
Keep that file out of version control if it holds host names you don't publish.

## Upgrade, check, remove

```bash
helm upgrade 4texecutive charts/4texecutive -n 4texecutive --reuse-values --set image.tag=<new tag>
helm lint charts/4texecutive --set image.repository=x --set image.tag=y
helm template 4texecutive charts/4texecutive --set image.repository=x --set image.tag=y   # see the objects
helm uninstall 4texecutive -n 4texecutive   # keeps the data disk; see the notes to delete it
```

**Cost:** a running pod and its disk are billed for as long as they exist, and the disk stays
after `helm uninstall` until you delete its claim. Check your provider's pricing.

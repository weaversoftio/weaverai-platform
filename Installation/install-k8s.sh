#!/usr/bin/env bash
set -euo pipefail

# Installs a single-node kubeadm Kubernetes cluster and configures kubectl.

log_info() { echo -e "\033[0;34m[INFO]\033[0m $*"; }
log_success() { echo -e "\033[0;32m[OK]\033[0m $*"; }
log_warn() { echo -e "\033[1;33m[WARN]\033[0m $*"; }
die() { echo -e "\033[0;31m[ERROR]\033[0m $*" >&2; exit 1; }

[[ $EUID -ne 0 ]] || die "Run as a normal user (not root). sudo will be used where needed."

NODE_IP="$(ip addr show | grep 'inet ' | grep -v '127.0.0.1' | grep -v 'docker\|flannel\|cni\|weave\|br-' | awk '{print $2}' | cut -d/ -f1 | head -1)"
[[ -n "${NODE_IP}" ]] || die "Could not detect node IP"
log_info "Detected node IP: ${NODE_IP}"

log_info "Disabling swap..."
sudo swapoff -a
sudo sed -i '/\bswap\b/s/^/#/' /etc/fstab

log_info "Loading required kernel modules..."
cat <<EOF | sudo tee /etc/modules-load.d/k8s.conf
overlay
br_netfilter
EOF
sudo modprobe overlay
sudo modprobe br_netfilter

log_info "Applying sysctl settings..."
cat <<EOF | sudo tee /etc/sysctl.d/k8s.conf
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF
sudo sysctl --system >/dev/null

log_info "Installing containerd..."
sudo apt-get update -q
sudo apt-get install -y -q containerd
sudo mkdir -p /etc/containerd
containerd config default | sudo tee /etc/containerd/config.toml >/dev/null
# Enable systemd cgroup driver (required for k8s 1.22+)
sudo sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml
sudo systemctl restart containerd
sudo systemctl enable containerd

log_info "Installing kubeadm, kubelet, kubectl..."
sudo apt-get install -y -q apt-transport-https ca-certificates curl gpg conntrack
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.31/deb/Release.key | \
    sudo gpg --yes --dearmor -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
echo 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.31/deb/ /' | \
    sudo tee /etc/apt/sources.list.d/kubernetes.list
sudo apt-get update -q
sudo apt-get install -y -q kubelet kubeadm kubectl
sudo apt-mark hold kubelet kubeadm kubectl

log_info "Initializing cluster with kubeadm..."
sudo kubeadm init \
    --apiserver-advertise-address="${NODE_IP}" \
    --pod-network-cidr=10.244.0.0/16 \
    --cri-socket=unix:///run/containerd/containerd.sock

log_info "Configuring kubectl for ${USER}..."
mkdir -p "${HOME}/.kube"
sudo cp /etc/kubernetes/admin.conf "${HOME}/.kube/config"
sudo chown "${USER}:${USER}" "${HOME}/.kube/config"
chmod 600 "${HOME}/.kube/config"

export KUBECONFIG="${HOME}/.kube/config"
grep -qxF 'export KUBECONFIG=~/.kube/config' "${HOME}/.bashrc" \
    || echo 'export KUBECONFIG=~/.kube/config' >> "${HOME}/.bashrc"

log_info "Installing Flannel CNI..."
kubectl apply -f https://github.com/flannel-io/flannel/releases/latest/download/kube-flannel.yml

log_info "Removing control-plane taint so pods can schedule on single node..."
kubectl taint nodes --all node-role.kubernetes.io/control-plane- 2>/dev/null || true

log_info "Waiting for node to become Ready..."
until kubectl get nodes 2>/dev/null | grep -q " Ready"; do
    sleep 5
done

log_success "Kubernetes is ready."
kubectl get nodes

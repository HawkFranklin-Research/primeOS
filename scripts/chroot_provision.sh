#!/usr/bin/env bash
# Runs INSIDE the Ubuntu 26.04.1 LTS Server (resolute) chroot during Stage 2 (build-golden).
# Modular, profile-driven, and safe for both official Live Server ISO squashfs AND debootstrap.
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_SUSPEND=1
export PATH="/opt/node/bin:/opt/bun/bin:/opt/miniconda3/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

CODENAME="${HAWK_CODENAME:-resolute}"
MIRROR="${HAWK_MIRROR:-http://archive.ubuntu.com/ubuntu}"
DEFAULT_USER="${HAWK_USER:-coder}"
DEFAULT_PASS="${HAWK_PASS:?A nonempty password is required}"
TIMEZONE="${HAWK_TZ:-UTC}"
LOCALE="${HAWK_LOCALE:-en_US.UTF-8}"
BANNER_TITLE="${HAWK_BANNER_TITLE:-HAWK-OS 26.04.1 LTS — Portable Extended Coder}"

MOD_OPENCODE="${HAWK_MOD_OPENCODE:-1}"
MOD_REA="${HAWK_MOD_REA:-1}"
MOD_CHROME_MCP="${HAWK_MOD_CHROME_MCP:-1}"
MOD_OLLAMA="${HAWK_MOD_OLLAMA:-1}"
MOD_MINICONDA="${HAWK_MOD_MINICONDA:-1}"
MOD_UV="${HAWK_MOD_UV:-1}"
MOD_COLAB="${HAWK_MOD_COLAB:-1}"

EXTRA_APT="${HAWK_EXTRA_APT:-}"
EXTRA_PIP="${HAWK_EXTRA_PIP:-}"
EXTRA_NPM="${HAWK_EXTRA_NPM:-}"
HAS_POST_HOOK="${HAWK_HAS_POST_HOOK:-0}"
AUTOLOGIN_TTY1="${HAWK_AUTOLOGIN_TTY1:-0}"
AUTO_OPENCODE="${HAWK_AUTO_OPENCODE:-0}"

CACHE_DIR="/tmp/hawk-cache"
TPL_DIR="/tmp/hawk-templates"

echo ">>> [chroot 1/10] Configuring Ubuntu ${CODENAME} APT repositories, locales & cleaning live-ISO quirks..."
# Ensure clean deb822 / sources.list without broken cdrom: entries from ISO
rm -f /etc/apt/sources.list.d/cdrom.sources* /etc/apt/sources.list.d/ubuntu.sources.curtin* 2>/dev/null || true
sed -i '/cdrom/d' /etc/apt/sources.list 2>/dev/null || true
if [ ! -f /etc/apt/sources.list.d/ubuntu.sources ]; then
    cat > /etc/apt/sources.list << EOF
deb ${MIRROR} ${CODENAME} main restricted universe multiverse
deb ${MIRROR} ${CODENAME}-updates main restricted universe multiverse
deb ${MIRROR} ${CODENAME}-security main restricted universe multiverse
EOF
fi
# Disable cloud-init so USB boots cleanly offline without hanging waiting for metadata servers
mkdir -p /etc/cloud
touch /etc/cloud/cloud-init.disabled

apt-get update
apt-get install -y --no-install-recommends \
    locales tzdata ca-certificates gnupg curl wget git unzip xz-utils zstd

locale-gen "${LOCALE}"
update-locale LANG="${LOCALE}"
ln -sf "/usr/share/zoneinfo/${TIMEZONE}" /etc/localtime

echo ">>> [chroot 2/10] Installing Ubuntu 26.04.1 Server kernel, firmware, networking, growpart & CLI tools..."
apt-get install -y --no-install-recommends \
    linux-generic \
    linux-firmware \
    initramfs-tools \
    grub-efi-amd64-bin \
    grub-pc-bin \
    grub2-common \
    efibootmgr \
    cloud-guest-utils \
    systemd-sysv \
    dbus \
    sudo \
    openssh-server \
    network-manager \
    wpasupplicant \
    iw \
    iproute2 \
    iputils-ping \
    dnsutils \
    pciutils \
    usbutils \
    exfatprogs \
    dosfstools \
    parted \
    zram-tools \
    zsh \
    tmux \
    neovim \
    ripgrep \
    fd-find \
    fzf \
    htop \
    jq \
    tree \
    build-essential \
    pkg-config \
    python3 \
    python3-venv \
    python3-pip \
    libnss3 \
    libatk-bridge2.0-0 \
    libdrm2 \
    libxkbcommon0 \
    libgbm1 \
    libasound2t64

# Hand network management to NetworkManager so `nmtui` works cleanly on any borrowed Wi-Fi laptop
mkdir -p /etc/netplan
rm -f /etc/netplan/*.yaml 2>/dev/null || true
cat > /etc/netplan/01-hawk-network-manager.yaml << 'EOF'
network:
  version: 2
  renderer: NetworkManager
EOF
chmod 0600 /etc/netplan/01-hawk-network-manager.yaml

if [ -n "${EXTRA_APT}" ]; then
    echo ">>> [chroot 2a] Installing client extra_apt_packages: ${EXTRA_APT}"
    # shellcheck disable=SC2086
    apt-get install -y --no-install-recommends ${EXTRA_APT}
fi

if [ "${MOD_CHROME_MCP}" = "1" ]; then
    echo ">>> [chroot 2b] Installing Google Chrome / Chromium (snap-free) for chrome-devtools-mcp..."
    curl -fsSL -o /tmp/google-chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb || true
    if [ -s /tmp/google-chrome.deb ]; then
        apt-get install -y --no-install-recommends /tmp/google-chrome.deb || true
        rm -f /tmp/google-chrome.deb
    else
        apt-get install -y --no-install-recommends chromium-browser 2>/dev/null || true
    fi
fi

# Bake USB storage & ext4 modules into initramfs so ANY x86_64 machine boots cleanly from USB
for mod in uas usb_storage xhci_hcd xhci_pci ehci_hcd ehci_pci ohci_hcd ohci_pci sd_mod ext4; do
    grep -qxF "$mod" /etc/initramfs-tools/modules 2>/dev/null || echo "$mod" >> /etc/initramfs-tools/modules
done
update-initramfs -u -k all

echo ">>> [chroot 3/10] Configuring USB flash-wear protection (zram, volatile journald)..."
cat > /etc/default/zramswap << 'EOF'
ALGO=zstd
PERCENT=50
PRIORITY=100
EOF

mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/volatile-usb.conf << 'EOF'
[Journal]
Storage=volatile
RuntimeMaxUse=64M
EOF

systemctl enable NetworkManager ssh zramswap 2>/dev/null || true

echo ">>> [chroot 4/10] Creating user '${DEFAULT_USER}' with sudo & zsh..."
if ! id -u "${DEFAULT_USER}" >/dev/null 2>&1; then
    useradd -m -s /usr/bin/zsh -G sudo,adm,plugdev,netdev,video,render "${DEFAULT_USER}"
else
    chsh -s /usr/bin/zsh "${DEFAULT_USER}"
    usermod -aG sudo,adm,plugdev,netdev,video,render "${DEFAULT_USER}"
fi
printf '%s:%s\n' "${DEFAULT_USER}" "${DEFAULT_PASS}" | chpasswd
echo "${DEFAULT_USER} ALL=(ALL) NOPASSWD:ALL" > "/etc/sudoers.d/90-${DEFAULT_USER}"
chmod 0440 "/etc/sudoers.d/90-${DEFAULT_USER}"

echo ">>> [chroot 5/10] Installing Node.js LTS (/opt/node) & optional Bun (/opt/bun)..."
mkdir -p /opt/node
tar -xJf "${CACHE_DIR}/node-linux-x64.tar.xz" --strip-components=1 -C /opt/node
ln -sf /opt/node/bin/node /usr/local/bin/node
ln -sf /opt/node/bin/npm /usr/local/bin/npm
ln -sf /opt/node/bin/npx /usr/local/bin/npx

if [ "${MOD_OPENCODE}" = "1" ]; then
    unzip -oq "${CACHE_DIR}/bun-linux-x64.zip" -d /tmp/bun-extract
    mkdir -p /opt/bun/bin
    cp /tmp/bun-extract/bun-linux-x64/bun /opt/bun/bin/bun
    chmod +x /opt/bun/bin/bun
    ln -sf /opt/bun/bin/bun /usr/local/bin/bun
    ln -sf /opt/bun/bin/bun /usr/local/bin/bunx
    rm -rf /tmp/bun-extract
fi
echo "  Node: $(node --version) | npm: $(npm --version)"

if [ "${MOD_MINICONDA}" = "1" ]; then
    echo ">>> [chroot 6/10] Installing Latest Miniconda (/opt/miniconda3)..."
    if [ ! -x /opt/miniconda3/bin/conda ]; then
        bash "${CACHE_DIR}/Miniconda3-latest-Linux-x86_64.sh" -b -u -p /opt/miniconda3
    fi
    /opt/miniconda3/bin/conda config --system --set auto_activate_base true || true
    if [ -n "${EXTRA_PIP}" ]; then
        # shellcheck disable=SC2086
        /opt/miniconda3/bin/pip install --no-cache-dir ${EXTRA_PIP}
    fi
    /opt/miniconda3/bin/conda clean -a -y
    chown -R "${DEFAULT_USER}:${DEFAULT_USER}" /opt/miniconda3
fi

if [ "${MOD_UV}" = "1" ] || [ "${MOD_COLAB}" = "1" ]; then
    echo ">>> [chroot 6b] Installing uv + google-colab-cli..."
    tar -xzf "${CACHE_DIR}/uv-x86_64-unknown-linux-gnu.tar.gz" -C /tmp
    install -m 0755 /tmp/uv-x86_64-unknown-linux-gnu/uv /usr/local/bin/uv
    install -m 0755 /tmp/uv-x86_64-unknown-linux-gnu/uvx /usr/local/bin/uvx
    rm -rf /tmp/uv-x86_64-unknown-linux-gnu
    if [ "${MOD_COLAB}" = "1" ]; then
        su - "${DEFAULT_USER}" -c "UV_TOOL_DIR=/home/${DEFAULT_USER}/.local/share/uv/tools UV_TOOL_BIN_DIR=/home/${DEFAULT_USER}/.local/bin /usr/local/bin/uv tool install google-colab-cli"
        /usr/local/bin/uv cache clean || true
    fi
fi

if [ "${MOD_CHROME_MCP}" = "1" ]; then
    echo ">>> [chroot 6c] Installing chrome-devtools-mcp globally..."
    npm install -g chrome-devtools-mcp@latest
    ln -sf /opt/node/bin/chrome-devtools-mcp /usr/local/bin/chrome-devtools-mcp || true
fi

if [ -n "${EXTRA_NPM}" ]; then
    # shellcheck disable=SC2086
    npm install -g ${EXTRA_NPM}
fi

if [ "${MOD_OPENCODE}" = "1" ]; then
    echo ">>> [chroot 7/10] Installing & Building OpenCode (dev branch) in /opt/opencode..."
    if [ ! -d /opt/opencode/node_modules ]; then
        rm -rf /opt/opencode
        cp -a "${CACHE_DIR}/opencode-src" /opt/opencode
        cd /opt/opencode
        bun install
    else
        cd /opt/opencode
    fi
    bun run --cwd packages/cli script/build.ts --single --skip-install --skip-web-ui
    OPENCODE_BIN=$(find /opt/opencode/packages/cli/dist -type f -name opencode -executable | head -n 1)
    if [ -z "${OPENCODE_BIN}" ]; then
        echo "ERROR: Built opencode binary not found under /opt/opencode/packages/cli/dist" >&2
        exit 1
    fi
    ln -sf "${OPENCODE_BIN}" /usr/local/bin/opencode
    chown -R "${DEFAULT_USER}:${DEFAULT_USER}" /opt/opencode
fi

if [ "${MOD_REA}" = "1" ]; then
    echo ">>> [chroot 8/10] Installing & Building REA MCP in /opt/rea..."
    if [ ! -d /opt/rea/node_modules ]; then
        rm -rf /opt/rea
        cp -a "${CACHE_DIR}/rea-src" /opt/rea
        cd /opt/rea
        npm ci
    else
        cd /opt/rea
    fi
    npm run build
    chmod +x /opt/rea/scripts/rea.mjs
    ln -sf /opt/rea/scripts/rea.mjs /usr/local/bin/rea
    chown -R "${DEFAULT_USER}:${DEFAULT_USER}" /opt/rea
fi

if [ "${MOD_OLLAMA}" = "1" ]; then
    echo ">>> [chroot 9/10] Installing Ollama + systemd service..."
    tar --zstd -xf "${CACHE_DIR}/ollama-linux-amd64.tar.zst" -C /usr/local
    if ! id -u ollama >/dev/null 2>&1; then
        useradd -r -s /bin/false -U -m -d /usr/share/ollama ollama
    fi
    usermod -aG render,video ollama 2>/dev/null || true
    cat > /etc/systemd/system/ollama.service << 'EOF'
[Unit]
Description=Ollama Local LLM Service
After=network-online.target

[Service]
ExecStart=/usr/local/bin/ollama serve
User=ollama
Group=ollama
Restart=always
RestartSec=3
Environment="OLLAMA_HOST=127.0.0.1:11434"
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

[Install]
WantedBy=multi-user.target
EOF
    systemctl enable ollama.service
fi

echo ">>> [chroot 10/10] Wiring OpenCode config, shell profile, firstboot & MOTD..."
cat > /etc/profile.d/hawk-os.sh << 'EOF'
export PATH="$HOME/.local/bin:/opt/node/bin:/opt/bun/bin:/opt/miniconda3/bin:$PATH"
export OLLAMA_HOST="http://127.0.0.1:11434"
EOF
chmod 0644 /etc/profile.d/hawk-os.sh

USER_HOME="/home/${DEFAULT_USER}"
mkdir -p "${USER_HOME}/.config/opencode"
cp "${TPL_DIR}/opencode.jsonc" "${USER_HOME}/.config/opencode/opencode.jsonc"
ln -sf "${USER_HOME}/.config/opencode/opencode.jsonc" "${USER_HOME}/.config/opencode/opencode.json"

cat > "${USER_HOME}/.zshrc" << 'EOF'
source /etc/profile.d/hawk-os.sh
setopt HIST_IGNORE_DUPS SHARE_HISTORY
HISTFILE=~/.zsh_history
HISTSIZE=10000
SAVEHIST=10000
PROMPT='%F{cyan}%n@%m%f:%F{yellow}%~%f%# '
alias ll='ls -lah'
alias wifi='nmtui'

# Auto-launch OpenCode on local boot console (tty1) when enabled; exiting drops cleanly to zsh
if [[ "$(tty 2>/dev/null)" == "/dev/tty1" && -z "${HAWK_OPENCODE_LAUNCHED:-}" && -x /usr/local/bin/hawk-opencode-boot ]]; then
    export HAWK_OPENCODE_LAUNCHED=1
    /usr/local/bin/hawk-opencode-boot
fi
EOF
chown -R "${DEFAULT_USER}:${DEFAULT_USER}" "${USER_HOME}"

if [ "${AUTOLOGIN_TTY1}" = "1" ]; then
    mkdir -p /etc/systemd/system/getty@tty1.service.d
    cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf << EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin ${DEFAULT_USER} --noclear %I \$TERM
EOF
fi

if [ "${AUTO_OPENCODE}" = "1" ]; then
    cat > /usr/local/bin/hawk-opencode-boot << 'EOF'
#!/usr/bin/env bash
source /etc/profile.d/hawk-os.sh
echo ""
echo ">>> Starting OpenCode (dev)... Press 's' within 2s for a plain zsh shell (run 'wifi' for Wi-Fi)."
if read -r -t 2 -n 1 KEY && [[ "${KEY,,}" == "s" ]]; then
    echo ""
    echo ">>> Dropped to admin zsh shell (type 'opencode' anytime to launch)."
    exit 0
fi
echo ""
opencode || true
echo ""
echo ">>> Returned to admin zsh shell (sudo is passwordless; run 'opencode' or 'wifi' anytime)."
EOF
    chmod 0755 /usr/local/bin/hawk-opencode-boot
fi

# Install dynamic MOTD with client banner title
sed "s|HAWK-OS 26.04 LTS — Portable Extended Coder|${BANNER_TITLE}|g" "${TPL_DIR}/motd.sh" > /etc/update-motd.d/99-hawk-os
chmod 0755 /etc/update-motd.d/99-hawk-os

# First-boot service: generates unique SSH host keys AND auto-expands p4 if flashed from raw .img!
cat > /usr/local/sbin/hawk-os-firstboot.sh << 'EOF'
#!/usr/bin/env bash
set -euo pipefail
rm -f /etc/ssh/ssh_host_*
ssh-keygen -A

if [ -f /etc/hawk-os-grow-root ]; then
    ROOT_DEV=$(findmnt -nr -o SOURCE /)
    DISK=$(lsblk -no PKNAME "$ROOT_DEV" | head -n 1)
    PARTNUM=$(cat "/sys/class/block/$(basename "$ROOT_DEV")/partition" 2>/dev/null || echo "4")
    if [ -n "$DISK" ] && command -v growpart >/dev/null; then
        growpart "/dev/${DISK}" "${PARTNUM}" || true
        resize2fs "${ROOT_DEV}" || true
    fi
    rm -f /etc/hawk-os-grow-root
fi

touch /var/lib/hawk-os-firstboot.done
EOF
chmod 0755 /usr/local/sbin/hawk-os-firstboot.sh
install -m 0644 "${TPL_DIR}/firstboot-init.service" /etc/systemd/system/hawk-os-firstboot.service
systemctl enable hawk-os-firstboot.service

# Optional per-client custom post-provision script
if [ "${HAS_POST_HOOK}" = "1" ] && [ -x /tmp/hawk-post-hook.sh ]; then
    echo ">>> Running custom client post_provision_script..."
    /tmp/hawk-post-hook.sh
fi

# Clean caches & golden image hygiene
rm -f /etc/ssh/ssh_host_*
truncate -s 0 /etc/machine-id
rm -f /var/lib/dbus/machine-id
# Restore standard systemd-resolved symlink for target runtime
ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
npm cache clean --force || true
rm -rf /root/.bun/install/cache /root/.npm /root/.cache "/home/${DEFAULT_USER}/.cache/uv"
apt-get autoremove -y
apt-get clean
rm -rf /var/lib/apt/lists/*

echo ">>> [chroot] Provisioning complete!"

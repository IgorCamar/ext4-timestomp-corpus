#!/usr/bin/env bash
# Install the evaluated tools at fixed versions. Run INSIDE the VM as the
# normal user. FJTA and The Sleuth Kit use the versions FJTA lists as tested;
# Ubuntu 24.04 packages older ones, so they are built from source (takes some
# minutes). Plaso is its official container image, fixed by digest.
set -euo pipefail

FJTA_COMMIT=418242aa7fc20618c1bb269cf64a870a35301e94  # version 20260408
FJTA_DIR="${FJTA_DIR:-$HOME/fjta}"
TSK_VERSION=4.14.0
TSK_SHA256=fb6ea1801bcfc4c7d3a283d7592c6bd65add655411749513b5c429b86541e9a9
PLASO_DIGEST=sha256:3de91dfa0dd6885bf76f8a0c14ba4ce48e174e2acab97157aa0bbabe5a2d108e  # version 20261027

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
    build-essential curl docker.io git python3-dev python3-venv zlib1g-dev

# The Sleuth Kit goes to /usr/local, which comes before /usr/bin in PATH.
if ! /usr/local/bin/istat -V 2>/dev/null | grep -q "$TSK_VERSION"; then
    work=$(mktemp -d)
    curl -fsSL -o "$work/tsk.tar.gz" \
        "https://github.com/sleuthkit/sleuthkit/releases/download/sleuthkit-$TSK_VERSION/sleuthkit-$TSK_VERSION.tar.gz"
    echo "$TSK_SHA256  $work/tsk.tar.gz" | sha256sum -c -
    tar -xzf "$work/tsk.tar.gz" -C "$work"
    (cd "$work/sleuthkit-$TSK_VERSION" && ./configure --quiet --disable-java && make -s && sudo make -s install)
    sudo ldconfig
    rm -rf "$work"
fi

[ -d "$FJTA_DIR" ] || git clone -q https://github.com/mnrkbys/fjta.git "$FJTA_DIR"
git -C "$FJTA_DIR" checkout -q --detach "$FJTA_COMMIT"
python3 -m venv --clear "$FJTA_DIR/.venv"
"$FJTA_DIR/.venv/bin/pip" install -q \
    pytsk3==20250729 construct==2.10.70 python-magic==0.4.27 yaspin==3.4.0 \
    libewf-python==20240506 libvmdk-python==20240510 libvhdi-python==20240509
echo "FJTA ready in $FJTA_DIR"

sudo docker pull -q "log2timeline/plaso@$PLASO_DIGEST"
sudo docker tag "log2timeline/plaso@$PLASO_DIGEST" ext4tc-plaso
echo "Plaso ready as the ext4tc-plaso image"

# Disposable VM for building the corpus. Mounting loop images and changing
# the system clock (T4) must never happen on the host.
Vagrant.configure("2") do |config|
  config.vm.box = "bento/ubuntu-24.04"
  config.vm.hostname = "ext4tc"
  config.vm.synced_folder ".", "/vagrant"

  config.vm.provider "virtualbox" do |vb|
    vb.memory = 2048
    # More than one vCPU can hang the boot when VirtualBox runs on top of Hyper-V
    vb.cpus = 1
  end

  config.vm.provision "shell", inline: <<-SHELL
    set -e
    apt-get update -q
    apt-get install -y -q e2fsprogs python3 python3-yaml sleuthkit
    # T4 changes the clock: stop time sync so it is not undone mid-operation
    timedatectl set-ntp false || true
    echo 'export EXT4TC_DISPOSABLE_VM=1' > /etc/profile.d/ext4tc.sh
  SHELL
end

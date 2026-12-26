// UNO Q 功能包：Ubuntu 原生依赖及 Arduino 运行时策略，不引入 Debian 系统库。
{
  rootfs+: {
    package_sets+: {
      unoq: [
        'systemd', 'systemd-sysv', 'systemd-timesyncd', 'systemd-boot-efi', 'udev', 'initramfs-tools', 'kmod',
        'python3', 'binutils', 'gpiod', 'network-manager', 'wpasupplicant', 'wireless-regdb',
        'bluez', 'qrtr-tools', 'rmtfs', 'tqftpserv', 'iw', 'rfkill', 'alsa-ucm-conf', 'alsa-utils',
        'pipewire', 'pipewire-pulse', 'wireplumber', 'libspa-0.2-bluetooth',
        'docker.io', 'docker-compose-v2', 'docker-buildx', 'avahi-daemon', 'libnss-mdns',
        'libnss-myhostname', 'openssh-server', 'openssh-client',
        'bash-completion', 'zip', 'unzip', 'patch', 'file', 'tree', 'htop', 'minicom', 'evtest',
        'libwebkit2gtk-4.1-0', 'fonts-noto-color-emoji', 'inotify-tools', 'socat',
        'device-tree-compiler', 'ca-certificates', 'curl', 'git', 'sudo', 'zram-tools',
        'xfce4', 'lightdm', 'lightdm-gtk-greeter', 'xserver-xorg', 'xserver-xorg-video-fbdev',
        // 不安装 Recommends 时，Xfce 不会自动带入这些板端开发与桌面工具。
        'xfce4-terminal', 'mousepad', 'network-manager-gnome', 'blueman', 'pavucontrol',
        'policykit-1-gnome', 'onboard', 'xdg-utils', 'desktop-file-utils',
        'gvfs', 'gvfs-backends', 'thunar-volman', 'thunar-archive-plugin', 'xarchiver', 'ristretto',
        // 用 Noble 原生 WebKit 浏览器支持本机 Web 应用，避免 Chromium 过渡包依赖 Snap。
        'epiphany-browser', 'gstreamer1.0-tools', 'gstreamer1.0-plugins-good',
        'mesa-utils', 'mesa-vulkan-drivers', 'libgl1-mesa-dri', 'v4l-utils',
        'gstreamer1.0-libcamera', 'libcamera-tools', 'libusb-1.0-0', 'libgpiod2t64',
        'android-libbase', 'android-libboringssl', 'android-libcutils', 'android-liblog',
        'libprotobuf32t64',
        'e2fsprogs', 'dosfstools', 'locales', 'needrestart', 'dbus-user-session',
      ],
    },
    package_set: ['unoq'],
    default_session: 'xfce',
    // App CLI 与 MCU 上传服务沿用上游固定用户身份；sysupgrade 供上游
    // 90-arduino-sysupgrade 免密执行改板名与更新检查，与官方 preinst 建组一致。
    groups+: ['adm', 'video', 'docker', 'netdev', 'dialout', 'audio', 'render',
              'bluetooth', 'input', 'gpiod', 'sysupgrade', 'users'],
  },
}

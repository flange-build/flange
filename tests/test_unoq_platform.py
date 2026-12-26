"""UNO Q 的固定输入、Android 容器与 EFI 边界回归。"""

import gzip
import json
import struct
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from builder.config.jsonnet import JsonnetConfigLoader
from builder.config.validate import validate_canonical_config
from builder.paths import PROJECT_ROOT
from builder.platforms.qualcommqrb2210 import ACTIVE_DTB, BASE_DTB, required_artifacts
from builder.platforms.qualcommqrb2210.boot import (
    Qrb2210BootBuilder, render_entry, validate_arm64_efi,
)
from builder.platforms.qualcommqrb2210.bootloader import (
    extract_firmware, pack_android_v0, pack_uboot_payload,
)
from builder.platforms.qualcommqrb2210.kernel import Qrb2210KernelBuilder
from builder.platforms.qualcommqrb2210.rootfs import (
    Qrb2210RootfsBuilder, configure_desktop, configure_network_mode, prepare_carrier,
)
from builder.dtb_overlay import intree_overlays
from builder.workspace import Target, WorkspaceContext


@pytest.mark.parametrize("variant", ["debug", "release"])
def test_unoq_pins_sources_and_physical_partitions(variant):
    config = JsonnetConfigLoader(PROJECT_ROOT).evaluate_board(
        "arduino-uno-q", "default", variant)
    validate_canonical_config(config)
    assert config["sources"]["linux-unoq"]["commit"] == (
        "122c2c22d838ca826e7f4e7360df96fb4e8f7ad2")
    assert config["sources"]["u-boot-unoq"]["commit"] == (
        "8008ca96a4dc53ddb3e51b96ea7e86d881ab7969")
    assert config["kernel"]["device_tree"]["name"] == "qrb2210-arduino-imola"
    assert config["rootfs"]["hostname"] == "uno-q"
    assert {"xfce4-terminal", "onboard", "epiphany-browser", "network-manager-gnome",
            "blueman", "pavucontrol", "docker-buildx", "bash-completion"} <= set(
        config["rootfs"]["packages"]
    )
    assert config["sources"]["linux-unoq"]["commit"][:12] in (
        config["kernel"]["config"]["CONFIG_LOCALVERSION"]
    )
    assert config["bootloader"]["device_tree"] == "qcom/qrb2210-arduino-imola"
    assert [p["name"] for p in config["partitions"]["entries"]] == [
        "efi", "rootfs", "userdata"]
    assert not config["recovery"]["enabled"]
    assert config["kernel"]["config"]["CONFIG_DEBUG_INFO_NONE"] == (
        "y" if variant == "release" else "n")
    assert config["kernel"]["config"]["CONFIG_DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT"] == (
        "y" if variant == "debug" else "n")
    # release 由构建期置空并过期（官方首次配置契约）；debug 保留研发默认口令。
    user = config["rootfs"]["users"]["arduino"]
    if variant == "release":
        assert "password" not in user
    else:
        assert user["password"] == "arduino"
    assert {"sysupgrade", "users", "gpiod", "dialout"} <= set(config["rootfs"]["groups"])


def test_recovery_archive_rejects_path_escape(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("../escape", b"payload")
    with pytest.raises(ValueError, match="不安全路径"):
        extract_firmware(archive, tmp_path / "unpacked", "loader.elf")
    assert not (tmp_path / "escape").exists()


def test_recovery_archive_requires_loader_and_xml(tmp_path):
    archive = tmp_path / "good.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("firmware/loader.elf", b"loader")
        output.writestr("firmware/rawprogram0.xml", b"<data/>")
        output.writestr("firmware/patch0.xml", b"<patches/>")
    root = extract_firmware(archive, tmp_path / "out", "loader.elf")
    assert root == tmp_path / "out/firmware"
    with pytest.raises(ValueError, match="唯一"):
        extract_firmware(archive, tmp_path / "missing", "other.elf")


def test_uboot_payload_is_deterministic_gzip_with_dtb(tmp_path):
    binary, dtb = tmp_path / "u-boot.bin", tmp_path / "board.dtb"
    binary.write_bytes(b"uboot-binary" * 100)
    dtb.write_bytes(b"\xd0\x0d\xfe\xed" + b"dtb")
    first, second = tmp_path / "first", tmp_path / "second"
    pack_uboot_payload(binary, dtb, first)
    pack_uboot_payload(binary, dtb, second)
    assert first.read_bytes() == second.read_bytes()
    payload = first.read_bytes()
    assert payload.endswith(dtb.read_bytes())
    assert gzip.decompress(payload[:-len(dtb.read_bytes())]) == binary.read_bytes()


def test_android_v0_load_addresses_and_page_boundaries(tmp_path):
    payload, image = tmp_path / "payload", tmp_path / "boot.img"
    payload.write_bytes(b"K" * 4097)
    pack_android_v0(payload, image)
    data = image.read_bytes()
    assert data[:8] == b"ANDROID!"
    assert struct.unpack_from("<10I", data, 8) == (
        4097, 0x80008000, 0, 0, 0, 0, 0x80000100, 4096, 0, 0)
    assert data[4096:8193] == payload.read_bytes()
    assert len(data) == 12288
    assert set(data[8193:]) == {0}
    payload.write_bytes(b"K" * (4 * 1024 * 1024))
    with pytest.raises(ValueError, match="4 MiB"):
        pack_android_v0(payload, image)


@pytest.mark.parametrize("machine,accepted", [(0xAA64, True), (0x8664, False)])
def test_efi_requires_arm64_machine(tmp_path, machine, accepted):
    data = bytearray(128)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 64)
    data[64:68] = b"PE\0\0"
    struct.pack_into("<H", data, 68, machine)
    path = tmp_path / "boot.efi"
    path.write_bytes(data)
    if accepted:
        validate_arm64_efi(path)
    else:
        with pytest.raises(ValueError, match="ARM64"):
            validate_arm64_efi(path)


def test_efi_entry_uses_kernel_dtb_and_initrd():
    text = render_entry({"boot": {"kernel_args": "root=PARTLABEL=rootfs rootwait"}}, "unoq")
    assert "linux /Image\n" in text
    assert "initrd /initrd.img\n" in text
    assert "devicetree /dtb/unoq.dtb\n" in text
    with pytest.raises(ValueError, match="单行"):
        render_entry({"boot": {"kernel_args": "root=/dev/foo\nlinux /bad"}}, "unoq")


def test_kernel_builds_combined_dtb_and_modules(tmp_path):
    builder = Qrb2210KernelBuilder(Mock(), Mock())
    builder.make = Mock()
    config = {"kernel": {"device_tree": {"directory": "qcom", "name": "qrb2210-arduino-imola"}}}
    builder.compile(tmp_path, config)
    assert builder.make.call_args_list[0].args[1] == [
        "Image", "qcom/qrb2210-arduino-imola.dtb", "modules"]
    assert builder.make.call_args_list[1].args[1] == ["modules_install"]


def test_carrier_overlays_are_readable_outside_build_container(tmp_path: Path) -> None:
    config = JsonnetConfigLoader(PROJECT_ROOT).evaluate_board("arduino-uno-q", "default", "release")
    builder = Qrb2210KernelBuilder(Mock(), Mock())
    target = Target("arduino-uno-q", "default", "release")
    builder.context = WorkspaceContext(PROJECT_ROOT, tmp_path, tmp_path / ".build", target)
    source = tmp_path / "arch/arm64/boot/dts/qcom"
    source.mkdir(parents=True)
    names = intree_overlays(config)
    assert names
    for name in names:
        (source / name).write_text(name)
    outputs = builder.collect(tmp_path, config)
    directory = outputs["dtbos"]
    assert directory.stat().st_mode & 0o005 == 0o005
    assert {path.read_text() for path in directory.iterdir()} == set(names)
    assert outputs["base_dtb"] == source / f"{BASE_DTB}.dtb"


def test_boot_artifacts_are_required(tmp_path):
    config = {"bootloader": {"firehose_loader": "prog_firehose_ddr.elf"}}
    outputs = required_artifacts("bootloader", tmp_path, config)
    assert {p.name for p in outputs} == {"firmware", "firehose", "uboot"}
    assert all(p.required and not p.allow_empty for p in outputs)
    assert {p.path.name for p in required_artifacts("rootfs", tmp_path, config)} == {
        "rootfs.img", "userdata.img", "initrd.img", "bootaa64.efi", "packages.manifest"}


def test_boot_refuses_missing_declared_initrd_before_packaging(tmp_path):
    kernel = tmp_path / "kernel"
    kernel.mkdir()
    (kernel / "Image").write_bytes(b"kernel")
    (kernel / "unoq.dtb").write_bytes(b"dtb")
    (kernel / f"{BASE_DTB}.dtb").write_bytes(b"base")
    docker = Mock()
    builder = Qrb2210BootBuilder(docker, Mock())
    builder.context = SimpleNamespace(target_dir=tmp_path)
    config = {"kernel": {"device_tree": {"directory": "qcom", "name": "unoq"}}}
    with pytest.raises(FileNotFoundError, match="initrd"):
        builder.build(config)
    docker.run.assert_not_called()


def test_rootfs_applies_official_first_setup_password_policy():
    source = (PROJECT_ROOT / "builder/platforms/qualcommqrb2210/rootfs.py").read_text()
    assert '["passwd", "-d", "arduino"]' in source
    assert '["chage", "-d", "0", "arduino"]' in source


@pytest.mark.parametrize("variant", ["debug", "release"])
def test_waveshare_display_101a_merges_carrier_and_panel_on_base_dtb(variant):
    from builder.dtb_overlay import build_overlays, intree_overlays
    config = JsonnetConfigLoader(PROJECT_ROOT).evaluate_board(
        "arduino-uno-q", "waveshare-display-10.1a", variant)
    validate_canonical_config(config)
    # carrier-media 必须最后合并，否则两份 pca9555 的 phandle 冲突使 LED 引用悬空。
    overlays = ["qrb2210-arduino-imola-carrier-media-panel-10in_touch_a-dsi.dtbo",
                "qrb2210-arduino-imola-carrier-media.dtbo"]
    # DSI0 只能接一路：以不含 USB-C anx7625 视频 overlay 的 base DTB 为底。
    assert config["kernel"]["device_tree"]["name"] == "qrb2210-arduino-imola-base"
    assert set(overlays) <= set(intree_overlays(config))
    touch = "qrb2210-arduino-uno-q-waveshare-10.1a-touch.dtbo"
    assert config["boot"]["overlays"]["board"] == [touch]
    assert build_overlays(config) == overlays + [touch]
    assert not config["boot"]["overlays"]["enabled"]
    default = JsonnetConfigLoader(PROJECT_ROOT).evaluate_board("arduino-uno-q", "default", variant)
    assert not build_overlays(default)
    assert intree_overlays(default) == intree_overlays(config)


def test_waveshare_display_rotation_script_is_panel_scoped_and_never_fails():
    board = PROJECT_ROOT / "components/board/arduino-uno-q"
    script = (board / "overlay/usr/lib/flange/unoq/waveshare-display-setup").read_text()
    # LightDM 在 display-setup 失败时放弃 seat：脚本只认 10.1" 面板且总返回 0。
    assert "waveshare,10.1-dsi-touch-a" in script
    assert "--rotate right || true" in script and script.rstrip().endswith("exit 0")
    dtso = (board / "dtso/qrb2210-arduino-uno-q-waveshare-10.1a-touch.dtso").read_text()
    # 触摸与显示同向：xrandr right 对应先翻转 X 再交换 XY。
    for prop in ("touchscreen-inverted-x", "touchscreen-swapped-x-y",
                 "touchscreen-size-x = <800>", "touchscreen-size-y = <1280>"):
        assert prop in dtso


@pytest.mark.parametrize("product", ["default", "waveshare-display-10.1a"])
def test_efi_carrier_files_and_fallback(tmp_path: Path, product: str) -> None:
    config = JsonnetConfigLoader(PROJECT_ROOT).evaluate_board("arduino-uno-q", product, "release")
    target = Target("arduino-uno-q", product, "release")
    context = WorkspaceContext(PROJECT_ROOT, tmp_path, tmp_path / ".build", target)
    root = context.target_dir
    kernel = root / "kernel"
    (kernel / "overlay").mkdir(parents=True)
    (root / "rootfs").mkdir()
    efi = bytearray(128)
    efi[:2] = b"MZ"
    struct.pack_into("<I", efi, 0x3c, 64)
    struct.pack_into("<4sH", efi, 64, b"PE\0\0", 0xAA64)
    (kernel / "Image").write_bytes(efi)
    (root / "rootfs/bootaa64.efi").write_bytes(efi)
    (root / "rootfs/initrd.img").write_bytes(b"initrd")
    (kernel / f"{BASE_DTB}.dtb").write_bytes(b"base")
    if product == "default":
        (kernel / f"{ACTIVE_DTB}.dtb").write_bytes(b"usb-c")
    else:
        overlays = root / "device-tree-overlay/overlays"
        overlays.mkdir(parents=True)
        (overlays / config["boot"]["overlays"]["board"][0]).write_bytes(b"touch")

    media = f"{ACTIVE_DTB}-carrier-media"
    expected = {f"{media}.dtbo", f"{ACTIVE_DTB}-video_sound-usbc.dtbo"}
    expected.update(f"{media}-panel-{size}in_touch_a-dsi.dtbo" for size in (5, 8, 10))
    expected.update(f"{media}-camera-imx219-csi{port}-{lanes}lanes.dtbo"
                    for port in (0, 1) for lanes in (2, 4))
    assert set(intree_overlays(config)) == expected
    for name in expected:
        (kernel / "overlay" / name).write_text(name)

    def run(args: list[str], **kwargs: object) -> None:
        if args[0] == "fdtoverlay":
            assert Path(args[2]).read_bytes() == b"base"
            Path(args[4]).write_bytes(b"panel")

    docker = Mock()
    docker.run.side_effect = run
    builder = Qrb2210BootBuilder(docker, None)
    builder.context = context
    builder.build(config)
    esp = builder._work / "esp"
    dtbs = esp / "dtb/qcom"
    assert {p.name for p in dtbs.glob("*.dtbo")} == expected
    assert (dtbs / f"{BASE_DTB}.dtb").read_bytes() == b"base"
    active = dtbs / f"{ACTIVE_DTB}.dtb"
    assert active.read_bytes() == (b"usb-c" if product == "default" else b"panel")
    entries = esp / "loader/entries"
    assert f"devicetree /dtb/qcom/{ACTIVE_DTB}.dtb" in (entries / "flange.conf").read_text()
    assert "devicetree /dtb/factory.dtb" in (entries / "factory.conf").read_text()
    original = active.read_bytes()
    active.write_bytes(b"changed")
    assert (esp / "dtb/factory.dtb").read_bytes() == original
    (kernel / "overlay" / f"{media}.dtbo").unlink()
    with pytest.raises(FileNotFoundError, match="carrier-media"):
        builder.build(config)

    prepare_carrier(tmp_path, config)
    state = tmp_path / "var/lib/arduino-linux-config/status/media-carrier.json"
    assert state.parent.is_dir()
    if product == "default":
        assert not state.exists()
    else:
        status = json.loads(state.read_text())
        assert status["current_status"] == status["next_status"]
        assert status["current_status"]["devices"]["display"]["option"] == "10-dsi-touch-a"
    state.write_text("existing")
    prepare_carrier(tmp_path, config)
    assert state.read_text() == "existing"


def test_desktop_provisioning_preserves_existing_preferences(tmp_path: Path) -> None:
    home = tmp_path / "home/arduino"
    home.mkdir(parents=True)
    config = {"product": "default", "variant": "release"}
    (home / ".profile").write_text("user profile")
    for name in ("etc/skel/.bashrc", "etc/skel/.profile", "etc/xdg/autostart/ArduinoAppLab.desktop",
                 "usr/share/applications/ArduinoAppLab.desktop"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("default")
    configure_desktop(tmp_path, config)
    assert (home / ".profile").read_text() == "user profile"
    assert (home / ".bashrc").read_text() == "default"
    assert (home / ".local/share/arduino-cloud-connector").stat().st_mode & 0o777 == 0o700
    info = (tmp_path / "etc/buildinfo").read_text().splitlines()
    assert info[0].startswith("BUILD_ID=") and info[0].endswith("-flange-default-release")
    shortcut = home / "Desktop/ArduinoAppLab.desktop"
    assert shortcut.stat().st_mode & 0o111 == 0o111
    shortcut.write_text("custom")
    configure_desktop(tmp_path, config)
    assert shortcut.read_text() == "custom"


@pytest.mark.parametrize("variant,action", [("release", "disable"), ("debug", "enable")])
def test_network_mode_uses_services_and_per_board_host_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variant: str, action: str
) -> None:
    from builder.rootfs import RootfsBuilder

    ssh = tmp_path / "etc/ssh"
    ssh.mkdir(parents=True)
    (ssh / "ssh_host_ed25519_key").touch()
    (ssh / "ssh_host_ed25519_key.pub").touch()
    (ssh / "sshd_config").touch()

    def customize(self: RootfsBuilder, root: Path, config: dict) -> None:
        assert not list((root / "etc/ssh").glob("ssh_host_*"))
        assert (root / "etc/ssh/sshd_config").exists()

    monkeypatch.setattr(RootfsBuilder, "_build_phase2", customize)
    Qrb2210RootfsBuilder(Mock(), Mock())._build_phase2(tmp_path, {})
    chroot = Mock()
    configure_network_mode(chroot, variant)
    selected = {
        unit: operation
        for call in chroot.run.call_args_list
        for command, operation, *units in call.args
        if command == "systemctl"
        for unit in units
    }
    assert selected["ssh.socket"] == "disable"
    assert selected["ssh.service"] == selected["avahi-daemon.service"] == action
    assert selected["avahi-daemon.socket"] == action

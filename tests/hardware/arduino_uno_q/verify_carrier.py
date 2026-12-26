#!/usr/bin/env python3
"""在临时目录检查 Media Carrier 全部设备树组合，不修改启动文件或板端状态。"""

import argparse
from itertools import product
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def check_tree(tree: Path, cameras: tuple[int, int], display: int) -> None:
    """复核最终引用，避免 fdtoverlay 返回成功但早期 overlay 的 phandle 失效。"""
    def read(node: str, prop: str) -> str:
        return subprocess.check_output(["fdtget", tree, node, prop], text=True).strip()

    def exists(node: str) -> bool:
        return subprocess.run(["fdtget", "-l", tree, node], capture_output=True).returncode == 0

    def check(test: bool, message: str) -> None:
        if not test:
            raise ValueError(f"camera={cameras} display={display}：{message}")

    def reference(node: str, prop: str, label: str) -> None:
        expected = read(read("/__symbols__", label), "phandle")
        check(read(node, prop).split()[0] == expected, f"{node} 的 {prop} 未指向 {label}")

    reference("/leds/led1-blue", "gpios", "pca9555")
    for port, lanes in enumerate(cameras):
        node = f"/soc@0/cci@5c1b000/i2c-bus@{port}/sensor@10"
        check(exists(node) == bool(lanes), f"CSI{port} 传感器状态错误")
        if not lanes:
            continue
        reference(node, "reset-gpios", "pca9555")
        reference(node, "clocks", "cam24m")
        for rail in ("VANA", "VDIG", "VDDL"):
            reference(node, rail + "-supply", f"cam_pwr_csi{port}")
        data_lanes = read(node + "/port/endpoint", "data-lanes")
        check(len(data_lanes.split()) == lanes, f"CSI{port} 通道数错误")
    panel = "/soc@0/display-subsystem@5e00000/dsi@5e94000/dsi_panel@0"
    check(exists(panel) == bool(display), "DSI 面板状态错误")
    if display:
        check(f"waveshare,{display}." in read(panel, "compatible"), "面板型号错误")
    check(exists("/sound/hdmi-i2s-dai-link") == (display == 0), "USB-C 音频路径错误")


def verify(directory: Path, tool: Path) -> None:
    board = "qrb2210-arduino-imola"
    media = f"{board}-carrier-media"
    with TemporaryDirectory() as temporary:
        tree = Path(temporary) / "merged.dtb"
        for left, right, display in product((0, 2, 4), (0, 2, 4), (0, 5, 8, 10)):
            cameras = (left, right)
            names = [f"{media}.dtbo"]
            for port, lanes in enumerate(cameras):
                if lanes:
                    names.append(f"{media}-camera-imx219-csi{port}-{lanes}lanes.dtbo")
            names.append(f"{media}-panel-{display}in_touch_a-dsi.dtbo" if display
                         else f"{board}-video_sound-usbc.dtbo")
            # 官方工具按文件名排序，改变顺序会掩盖共享 GPIO 节点的引用问题。
            subprocess.run([tool, "-i", directory / f"{board}-base.dtb", "-o", tree,
                            *(directory / name for name in sorted(names))], check=True)
            check_tree(tree, cameras, display)
    print("36 种设备树组合检查通过，尚需实板验证外设。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb-dir", type=Path, default=Path("/boot/efi/dtb/qcom"))
    parser.add_argument("--fdtoverlay", type=Path,
                        default=Path("/usr/lib/flange/unoq/bin/fdtoverlay"))
    args = parser.parse_args()
    verify(args.dtb_dir, args.fdtoverlay)

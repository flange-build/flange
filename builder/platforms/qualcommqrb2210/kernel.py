"""UNO Q 官方 ARM64 内核、合成设备树与匹配模块构建。"""

import shutil
from pathlib import Path

from builder.config.canonical import kernel_device_tree
from builder.kernel_base import KernelBuilder
from builder.dtb_overlay import intree_overlays, copy_declared_overlays
from builder.platforms.qualcommqrb2210 import BASE_DTB


class Qrb2210KernelBuilder(KernelBuilder):
    component = "kernel"
    ARCH = "arm64"
    CROSS = "aarch64-linux-gnu-"

    def configure(self, src_dir: Path, config: dict):
        self.CROSS = config["kernel"].get("cross_compile", self.CROSS)
        self._write_case_insensitive_fix(src_dir)
        # 此位置由 component_plan 纳入内容哈希，不能读取未声明的临时片段。
        fragment_dir = (self.components_root / "board" / config["board"]
                        / "patches" / "kernel")
        for fragment in sorted(fragment_dir.glob("*.config")):
            shutil.copyfile(fragment, src_dir / "arch/arm64/configs" / fragment.name)
        targets = self._resolve_defconfig_targets(src_dir, config["kernel"]["defconfig"])
        for target in targets:
            self.make(src_dir, [target], arch=self.ARCH, cross=self.CROSS)
        override = self._write_config_override_fragment(src_dir, config)
        if override:
            self.make(src_dir, [override], arch=self.ARCH, cross=self.CROSS)
        self.make(src_dir, ["olddefconfig"], arch=self.ARCH, cross=self.CROSS)

    def compile(self, src_dir: Path, config: dict):
        directory, name = kernel_device_tree(config)
        # 7.0 的最终 DTB 由内核 Makefile 合成 base + USB-C 音视频 overlay。
        overlays = intree_overlays(config)
        extra = [f"CC=ccache {self.CROSS}gcc", "HOSTCC=ccache gcc"]
        if overlays:
            extra.append("DTC_FLAGS=-@")
        self.make(src_dir, ["Image", f"{directory}/{name}.dtb", "modules"]
                  + [f"{directory}/{overlay}" for overlay in overlays],
                  arch=self.ARCH, cross=self.CROSS, jobs=config.get("jobs", 0),
                  extra=extra,
                  label="编译 UNO Q 内核、设备树和模块")
        if overlays:
            self._compile_fdtoverlay(src_dir)
        self._compile_oot_modules(src_dir, config, config.get("jobs", 0))
        staging = src_dir / "_modules_staging"
        self._clean_modules_staging(staging)
        staging.mkdir(exist_ok=True)
        self.make(src_dir, ["modules_install"], arch=self.ARCH, cross=self.CROSS,
                  extra=[f"INSTALL_MOD_PATH={staging}", "INSTALL_MOD_STRIP=1"])
        self._install_oot_modules(src_dir, config, staging)
        for name in ("source", "build"):
            for link in (staging / "lib/modules").glob(f"*/{name}"):
                if link.is_symlink():
                    link.unlink()

    def _compile_fdtoverlay(self, src_dir: Path) -> None:
        # Noble 的 libfdt 1.7.0 会覆盖多个 DTBO 共享节点的 phandle。
        # 使用同一份已锁定内核源码中的 libfdt，为板端单独交叉编译合并工具。
        dtc = src_dir / "scripts/dtc"
        self.docker.run([
            f"{self.CROSS}gcc", "-O2", "-s", "-static", "-DNO_YAML", "-Ilibfdt",
            "fdtoverlay.c", "util.c", *map(str, sorted((dtc / "libfdt").glob("*.c"))),
            "-o", "fdtoverlay-arm64",
        ], cwd=str(dtc), label="交叉编译 UNO Q 板端 fdtoverlay")

    def collect(self, src_dir: Path, config: dict) -> dict:
        directory, name = kernel_device_tree(config)
        outputs = {
            "image": src_dir / "arch/arm64/boot/Image",
            "dtb": src_dir / f"arch/arm64/boot/dts/{directory}/{name}.dtb",
            "modules": src_dir / "_modules_staging",
            "config": src_dir / ".config",
        }
        names = intree_overlays(config)
        if names:
            if name != BASE_DTB:
                outputs["base_dtb"] = src_dir / f"arch/arm64/boot/dts/{directory}/{BASE_DTB}.dtb"
            outputs["fdtoverlay"] = src_dir / "scripts/dtc/fdtoverlay-arm64"
            # mkdtemp 的工作目录仅容器内 root 可读，发布其下的普通目录供宿主复核。
            stage = self.work_dir("kernel-overlays") / "overlay"
            copy_declared_overlays(src_dir / f"arch/arm64/boot/dts/{directory}", stage, names)
            stage.chmod(0o755)
            outputs["dtbos"] = stage
        return outputs

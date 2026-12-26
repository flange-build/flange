"""用真实构建引擎验证镜像、刷写附属文件与成功清单的一致性。"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from builder.artifacts import ArtifactManifest
from builder.engine import BuildEngine
from builder.flash import FlashConfigGenerator
from builder.flash.spi import SPI_IDBLOADER_OFFSET, SPI_UBOOT_OFFSET
from builder.graph import DEPENDENCY_GRAPH, TaskPlan
from builder.platforms.rockchip.bootloader import RockchipBootloaderBuilder
from builder.platforms.rockchip.image import RockchipImageBuilder
from builder.workspace import Target, WorkspaceContext

FLASH_FILES = ("bootloader/spi.img", "parameter.txt", "flash-config.json")


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> BuildEngine:
    target = Target("board", "default", "release")
    context = WorkspaceContext(tmp_path, tmp_path, tmp_path / "out", target)
    config = {
        **target.to_dict(),
        "platform": "rockchip",
        "flash_storage": "SATA",
        "flash_spi_loader": True,
    }

    # spi.img 由 image 生成，却和上游共用目录。强制重建也让上游产物身份保持不变。
    def bootloader(self: RockchipBootloaderBuilder, plan: TaskPlan) -> dict[str, Path]:
        work = self.work_dir()
        files = {item.name: work / item.path.name for item in plan.outputs}
        for path in files.values():
            path.write_bytes(b"upstream")
        return files

    monkeypatch.setitem(DEPENDENCY_GRAPH, "image", ["bootloader"])
    monkeypatch.setattr(RockchipBootloaderBuilder, "execute", bootloader)
    engine = BuildEngine(config, context=context, output=MagicMock())
    engine.build("bootloader")
    return engine


def published_files(engine: BuildEngine) -> dict[str, bytes]:
    root = engine.context.target_dir
    names = ("image/raw.img", *FLASH_FILES, "bootloader/u-boot.itb")
    paths = [root / name for name in names]
    paths.append(engine.cache.manifest_path("image"))
    return {str(path.relative_to(root)): path.read_bytes() for path in paths if path.exists()}


def build_image(
    engine: BuildEngine, version: str, failure: str | None = None, *, force: str = "image"
) -> None:
    previous = published_files(engine)

    write = ArtifactManifest.write

    def write_manifest(
        self: ArtifactManifest, path: Path, **kwargs: object
    ) -> ArtifactManifest:
        if self.task_id == "image":
            fail()
        return write(self, path, **kwargs)

    def fail() -> None:
        # 在异常抛出前检查，避免只验证了事后回滚。
        assert published_files(engine) == previous
        raise OSError(failure)

    def recipe(self: RockchipImageBuilder, config: dict) -> dict[str, Path]:
        image = self.work_dir() / "raw.img"
        image.write_text(version)
        return {"image": image}

    def generate(
        self: FlashConfigGenerator, config: dict, target_dir: Path, **kwargs: object
    ) -> Path:
        for name in FLASH_FILES:
            path = target_dir / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{version}:{name}")
        if failure == "generate":
            fail()
        return target_dir / "flash-config.json"

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(RockchipImageBuilder, "build", recipe)
        patch.setattr(FlashConfigGenerator, "generate", generate)
        if failure == "manifest":
            patch.setattr(ArtifactManifest, "write", write_manifest)
        engine.build("image", force=force)


@pytest.mark.parametrize("failure", ["generate", "manifest"])
@pytest.mark.parametrize(
    "rebuild,force", [(False, "image"), (True, "image"), (True, "all")],
    ids=["first", "rebuild", "rebuild-all"],
)
def test_image_失败后产物和清单保持原状(
    engine: BuildEngine, failure: str, rebuild: bool, force: str
) -> None:
    plan = engine.plan("image")[-1]
    if rebuild:
        build_image(engine, "old")
        assert engine.cache.is_up_to_date(plan)
    previous = published_files(engine)

    with pytest.raises(OSError, match=f"^{failure}$"):
        build_image(engine, "new", failure, force=force)

    assert published_files(engine) == previous
    assert engine.cache.is_up_to_date(plan) == rebuild
    if not rebuild:
        assert not (engine.context.target_dir / "image").exists()


def test_image_重建成功更新产物和清单(engine: BuildEngine) -> None:
    build_image(engine, "old")
    manifest = engine.cache.manifest_path("image")
    previous = manifest.read_bytes()
    build_image(engine, "new")

    root = engine.context.target_dir
    assert (root / "image/raw.img").read_text() == "new"
    for name in FLASH_FILES:
        assert (root / name).read_text() == f"new:{name}"
    assert (root / "bootloader/u-boot.itb").read_bytes() == b"upstream"
    assert manifest.read_bytes() != previous
    assert engine.cache.is_up_to_date(engine.plan("image")[-1])


def test_SPI合成从上游读取并只写暂存区(engine: BuildEngine, tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    config = dict(engine.config, flash_storage="", partitions={"entries": []})
    FlashConfigGenerator().generate(config, staging, context=engine.context)
    firmware = (staging / "bootloader/spi.img").read_bytes()
    for offset in (SPI_IDBLOADER_OFFSET, SPI_UBOOT_OFFSET):
        assert firmware[offset:].startswith(b"upstream")
    assert not (engine.context.target_dir / "bootloader/spi.img").exists()


@pytest.mark.parametrize("name", ["image", *FLASH_FILES])
@pytest.mark.parametrize("phase", ["save", "install", "cancel", "first"])
def test_image_切换任一文件失败都逆序恢复(
    engine: BuildEngine, monkeypatch: pytest.MonkeyPatch, name: str, phase: str
) -> None:
    if phase != "first":
        build_image(engine, "old")
    previous = published_files(engine)
    root = engine.context.target_dir
    rename = Path.rename

    def interrupt(source: Path, destination: Path) -> Path:
        selected = source if phase == "save" else destination
        if selected == root / name:
            monkeypatch.setattr(Path, "rename", rename)
            if phase == "cancel":
                rename(source, destination)
                raise KeyboardInterrupt
            raise OSError("切换失败")
        return rename(source, destination)

    monkeypatch.setattr(Path, "rename", interrupt)
    with pytest.raises(KeyboardInterrupt if phase == "cancel" else OSError):
        build_image(engine, "new")
    assert published_files(engine) == previous
    assert engine.cache.is_up_to_date(engine.plan("image")[-1]) == (phase != "first")
    assert not list(root.glob(".image-*"))


@pytest.mark.parametrize("changed", ["spi", "bootloader"])
def test_bootloader_重建不沿用损坏或与新产物不匹配的SPI(
    engine: BuildEngine, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    build_image(engine, "old")
    spi = engine.context.target_dir / "bootloader/spi.img"
    if changed == "spi":
        spi.write_bytes(b"bad")
    else:
        execute = RockchipBootloaderBuilder.execute

        def rebuild(self: RockchipBootloaderBuilder, plan: TaskPlan) -> dict[str, Path]:
            outputs = execute(self, plan)
            outputs["bootloader"].write_bytes(b"changed")
            return outputs

        monkeypatch.setattr(RockchipBootloaderBuilder, "execute", rebuild)
    engine.build("bootloader", force="bootloader")
    assert not spi.exists()
    assert not engine.cache.is_up_to_date(engine.plan("image")[-1])

"""核对 UNO Q 示例和 Zephyr 平台所需的离线库。"""

import json
from pathlib import Path


PACKAGE = Path(__file__).resolve().parents[1] / 'components/packages/arduino-unoq-runtime'

# App CLI 0.13.0 的 27 份 sketch.yaml 中，5 份使用相同的 default 库清单，其余为空。
# 版本取自示例。Arduino_Modulino 的 library.properties 只列出了依赖名。
PROFILE_LIBRARIES = {
    'Arduino_Modulino': '0.7.0',
    'ArduinoGraphics': '1.1.4',
    'Arduino_HS300x': '1.0.0',
    'Arduino_LPS22HB': '1.0.2',
    'Arduino_LSM6DSOX': '1.1.2',
    'Arduino_LTR381RGB': '1.0.0',
    'STM32duino VL53L4CD': '1.0.5',
    'STM32duino VL53L4ED': '1.0.1',
}


def test_example_profile_and_platform_libraries_are_indexed() -> None:
    entries = json.loads((PACKAGE / 'library_index.json').read_text())['libraries']
    indexed = {entry['name']: entry for entry in entries}
    versions = {name: entry['version'] for name, entry in indexed.items()}
    assert PROFILE_LIBRARIES.items() <= versions.items()
    dependencies = indexed['Arduino_Modulino']['dependencies']
    assert {dep['name'] for dep in dependencies} == PROFILE_LIBRARIES.keys() - {'Arduino_Modulino'}

    # 示例未指定平台版本，CLI 还会加载所装 Zephyr 平台的库依赖。
    packages = json.loads((PACKAGE / 'package_index.json').read_text())['packages']
    (zephyr,) = (
        platform
        for package in packages if package['name'] == 'arduino'
        for platform in package['platforms'] if platform['architecture'] == 'zephyr'
    )
    required = {dep['name']: dep['version'] for dep in zephyr['libraryDependencies']}
    assert 'Arduino_RouterBridge' in required
    assert required.items() <= versions.items()
    for entry in entries:
        assert {dep['name'] for dep in entry.get('dependencies', [])} <= indexed.keys()


def test_library_archives_match_index_and_install_paths() -> None:
    entries = json.loads((PACKAGE / 'library_index.json').read_text())['libraries']
    resources = json.loads((PACKAGE / 'resources.lock.json').read_text())['resources']
    archives = [item for item in resources if item['kind'] == 'library-zip']
    locked = {item['name']: item for item in archives}
    assert PROFILE_LIBRARIES.keys() <= locked.keys()
    assert {entry['name'] for entry in entries} == locked.keys()
    assert len(entries) == len(locked) == len(archives)

    for entry in entries:
        name = entry['name']
        archive = locked[name]
        folder = name.replace(' ', '_')
        assert archive['destination'] == f'home/arduino/Arduino/libraries/{folder}'
        assert archive['version'] == entry['version']
        assert entry['archiveFileName'] == f"{folder}-{entry['version']}.zip"
        assert archive['url'] == entry['url']
        assert archive['url'].startswith('https://downloads.arduino.cc/libraries/')
        assert archive['url'].endswith('/' + entry['archiveFileName'])
        assert entry['checksum'] == 'SHA-256:' + archive['sha256']
        assert entry['size'] > 0

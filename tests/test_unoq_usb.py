"""普通临时目录模拟 configfs 自动属性和挂载；不操作真实设备或 /sys。"""
import os
import pathlib
import shlex
import shutil
import subprocess

import pytest


ROOTFS = (pathlib.Path(__file__).resolve().parents[1]
          / 'components/packages/arduino-unoq-runtime/usb/rootfs')
GADGET = 'config/usb_gadget/flange_unoq'
SERIAL_READY = '/run/flange-unoq-serial.ready'


@pytest.fixture
def gadget(tmp_path):
    """模拟 configfs 自动属性与命令；不证明实板 USB 枚举。"""
    source = (ROOTFS / 'usr/lib/flange/unoq/adbd-usb-gadget').read_text()
    root = tmp_path
    mapping = {'/sys/kernel/config': str(root / 'config'), '/sys/class/udc': str(root / 'udc'),
               '/sys/firmware/devicetree/base/compatible': str(root / 'compatible'),
               '/sys/devices/soc0/serial_number': str(root / 'serial'),
               '/dev/usb-ffs/adb': str(root / 'ffs'), '/etc/hostname': str(root / 'hostname'),
               '/dev/ttyGS0': str(root / 'ttyGS0'), SERIAL_READY: str(root / 'serial.ready')}
    for old, new in mapping.items():
        source = source.replace(old, new)
    assert all(path not in source for path in ('/sys/', '/dev/', '/run/'))
    (root / 'config/usb_gadget').mkdir(parents=True)
    (root / 'config/.mockmounted').touch()
    (root / 'udc/controller').mkdir(parents=True)
    (root / 'compatible').write_bytes(b'arduino,imola\0qcom,qrb2210\0')
    (root / 'serial').write_text('123456\n')
    (root / 'hostname').write_text('unoq\n')
    (root / 'uid').write_text('1000\n')
    (root / 'port_num').write_text('0\n')
    # 只用空设备模拟字符设备类型，无需创建或访问串口。
    (root / 'ttyGS0').symlink_to(os.devnull)
    log = root / 'commands'
    log.touch()
    helpers = r'''
id() { cat "$MOCK_ROOT/uid"; }
echo() {
    if [[ $# == 1 && -z $1 ]]; then builtin echo unbind >> "$MOCK_LOG"; fi
    if [[ $1 == controller && -e $MOCK_ROOT/lost-bind ]]; then return 0; fi
    builtin echo "$@"
}
mountpoint() { [[ -f ${@: -1}/.mockmounted ]]; }
findmnt() { cat "$MOCK_ROOT/ffs/.mockmounted"; }
mount() {
    [[ ! -f $MOCK_ROOT/fail_mount ]] || return 1
    builtin echo "$*" > "$MOCK_ROOT/mount-args"
    builtin echo 'functionfs adb' > "${@: -1}/.mockmounted"
}
umount() { builtin echo umount >> "$MOCK_LOG"; /bin/rm "$1/.mockmounted"; }
systemctl() {
    [[ $* == 'stop arduino-router-serial.service' && ! -e $MOCK_ROOT/serial.ready ]] || return 1
    builtin echo stop-serial >> "$MOCK_LOG"
    [[ ! -f $MOCK_ROOT/fail_stop ]] || return 1
    /bin/rm -f "$MOCK_ROOT/serial-open"
}
sleep() {
    builtin echo wait >> "$MOCK_LOG"
    if [[ -e $MOCK_ROOT/late-udc ]]; then
        /bin/mkdir "$MOCK_ROOT/udc/controller"
        /bin/rm "$MOCK_ROOT/late-udc"
    fi
    if [[ -e $MOCK_ROOT/late-ffs ]]; then
        [[ ! -s $GADGET/UDC && ! -e $MOCK_ROOT/serial.ready ]] || return 1
        builtin echo 1 > "$GADGET/functions/ffs.adb/ready"
        if [[ -e $MOCK_ROOT/extra-udc ]]; then /bin/mkdir "$MOCK_ROOT/udc/second"; fi
    fi
}
mkdir() {
    /bin/mkdir "$@"
    if [[ -d $GADGET && ! -f $GADGET/UDC ]]; then touch "$GADGET/UDC"; fi
    if [[ -d $GADGET/functions/acm.GS0 && ! -e $GADGET/functions/acm.GS0/port_num ]]; then
        cp "$MOCK_ROOT/port_num" "$GADGET/functions/acm.GS0/port_num"
    fi
    if [[ -d $GADGET/functions/ffs.adb && ! -e $GADGET/functions/ffs.adb/ready ]]; then
        builtin echo 0 > "$GADGET/functions/ffs.adb/ready"
    fi
}
rm() { builtin echo "rm:$1" >> "$MOCK_LOG"; /bin/rm "$@"; }
rmdir() {
    builtin echo "rmdir:$1" >> "$MOCK_LOG"
    # 内核会等到已打开的串口关闭；在测试中立即失败，避免挂起。
    [[ $1 != "$GADGET/functions/acm.GS0" || ! -e $MOCK_ROOT/serial-open ]] || return 1
    # configfs 属性及空的默认组会由内核随父目录删除；普通目录需在模拟器中移除。
    /usr/bin/find "$1" -maxdepth 1 -type f -delete
    local group
    for group in strings functions configs; do
        if [[ -d $1/$group ]]; then /bin/rmdir "$1/$group" 2>/dev/null || true; fi
    done
    /bin/rmdir "$1"
}
'''
    prefix = f'MOCK_ROOT={shlex.quote(str(root))}\nMOCK_LOG={shlex.quote(str(log))}\n'
    script = root / 'gadget'
    script.write_text(prefix + helpers + source)

    def run(action, success=True, udc=''):
        result = subprocess.run(
            ['bash', str(script), action], text=True, capture_output=True,
            env={'PATH': os.defpath, 'ADBD_GADGET_UDC': udc}, timeout=5,
        )
        assert (result.returncode == 0) == success, result.stderr

    return root, log, run


def test_setup_activate_reset_are_idempotent_and_unbind_first(gadget):
    """重复操作不残留配置，解绑先于卸载及删除两种 USB 功能。"""
    root, log, run = gadget
    run('setup')
    run('setup')
    (root / GADGET / 'functions/ffs.adb/ready').write_text('1\n')
    run('activate')
    run('activate')
    log.write_text('')
    run('reset')
    lines = log.read_text().splitlines()
    assert lines[0] == 'unbind', lines
    assert lines.index('stop-serial') < lines.index('umount')
    for name in ['ffs.adb', 'acm.GS0']:
        assert next(i for i, line in enumerate(lines)
                    if line.endswith('/functions/' + name)) > lines.index('umount')
    assert not (root / GADGET).exists()
    run('reset')
    assert log.read_text().splitlines() == lines


def test_partial_setup_failure_can_be_reset(gadget):
    """模拟 FunctionFS 挂载失败，已创建的 ACM 与 FFS 均能完整清理。"""
    root, _, run = gadget
    (root / 'fail_mount').touch()
    run('setup', False)
    assert (root / GADGET / 'functions/acm.GS0').exists()
    run('reset')
    run('reset')
    assert not (root / GADGET).exists()


@pytest.mark.parametrize('invalid', ['multiple_udc', 'missing_udc', 'wrong_udc', 'board', 'uid',
                                     'empty_serial', 'multiline_serial', 'missing_hostname'])
def test_invalid_identity_or_controller_is_rejected_without_creating_gadget(gadget, invalid):
    """身份与控制器错误必须在创建配置之前拒绝。"""
    root, log, run = gadget
    if invalid == 'multiple_udc':
        (root / 'udc/second').mkdir()
    elif invalid == 'missing_udc':
        (root / 'udc/controller').rmdir()
    elif invalid == 'board':
        (root / 'compatible').write_bytes(b'qcom,other\0')
    elif invalid == 'uid':
        (root / 'uid').write_text('1001\n')
    elif invalid == 'empty_serial':
        (root / 'serial').write_text('\n')
    elif invalid == 'multiline_serial':
        (root / 'serial').write_text('123\n456\n')
    elif invalid == 'missing_hostname':
        (root / 'hostname').unlink()
    run('setup', False, udc='other' if invalid == 'wrong_udc' else '')
    assert not (root / GADGET).exists()
    if invalid == 'missing_udc':
        assert 0 < len(log.read_text().splitlines()) <= 10
        assert set(log.read_text().splitlines()) == {'wait'}
    else:
        assert log.read_text() == ''


def test_enumeration_waits_for_controller_and_adbd_descriptors(gadget):
    """延迟出现的 UDC 与 FunctionFS 描述符就绪后才绑定，保留官方身份、功能及权限。"""
    root, log, run = gadget
    gadget_dir = root / GADGET
    (root / 'udc/controller').rmdir()
    (root / 'late-udc').touch()
    run('setup', udc='controller')
    assert log.read_text().splitlines() == ['wait']
    assert (gadget_dir / 'UDC').read_text() == ''
    assert not (root / 'serial.ready').exists()
    assert (root / 'mount-args').read_text().split() == [
        '-t', 'functionfs', '-o', 'uid=1000,gid=1000', 'adb', str(root / 'ffs'),
    ]
    for path, value in {
        'idVendor': '0x2341',
        'idProduct': '0x0078',
        'strings/0x409/manufacturer': 'Arduino',
        'strings/0x409/product': 'UNO Q - unoq',
        'strings/0x409/serialnumber': '123456',
        'configs/c.1/strings/0x409/configuration': 'ADB Configuration',
        'configs/c.1/MaxPower': '120',
    }.items():
        assert (gadget_dir / path).read_text() == value + '\n'
    config = gadget_dir / 'configs/c.1'
    assert {item.name for item in config.iterdir() if item.is_symlink()} == {'ffs.adb', 'acm.GS0'}
    for function in ('ffs.adb', 'acm.GS0'):
        assert (config / function).samefile(gadget_dir / 'functions' / function)

    (root / 'late-ffs').touch()
    run('activate')
    assert log.read_text().splitlines() == ['wait', 'wait']
    assert (gadget_dir / 'UDC').read_text() == 'controller\n'
    assert (root / 'serial.ready').is_file()


@pytest.mark.parametrize('invalid', [
    'not_ready', 'missing_acm', 'wrong_ffs', 'wrong_udc', 'extra_udc', 'wrong_port', 'bad_tty',
])
def test_incomplete_configuration_never_binds_or_publishes_serial(gadget, invalid):
    root, log, run = gadget
    gadget_dir = root / GADGET
    run('setup')
    if invalid == 'extra_udc':
        (root / 'late-ffs').touch()
        (root / 'extra-udc').touch()
    elif invalid != 'not_ready':
        (gadget_dir / 'functions/ffs.adb/ready').write_text('1\n')
    if invalid == 'missing_acm':
        (gadget_dir / 'configs/c.1/acm.GS0').unlink()
    if invalid == 'wrong_ffs':
        link = gadget_dir / 'configs/c.1/ffs.adb'
        link.unlink()
        link.symlink_to(gadget_dir / 'functions/acm.GS0')
    if invalid == 'wrong_port':
        (gadget_dir / 'functions/acm.GS0/port_num').write_text('1\n')
    if invalid == 'bad_tty':
        (root / 'ttyGS0').unlink()
        (root / 'ttyGS0').touch()
    run('activate', False, udc='other' if invalid == 'wrong_udc' else '')
    assert (gadget_dir / 'UDC').read_text() == ''
    assert not (root / 'serial.ready').exists()
    if invalid == 'not_ready':
        assert 0 < log.read_text().splitlines().count('wait') <= 100
    run('reset')
    assert not gadget_dir.exists()


def test_dynamic_acm_number_must_match_official_router(gadget):
    """acm.GS0 实例名不决定序号，零号已被占用时不得代理另一条串口。"""
    root, log, run = gadget
    (root / 'port_num').write_text('1\n')
    run('setup', False)
    assert not (root / 'serial.ready').exists()
    run('reset')
    assert 'stop-serial' not in log.read_text()
    assert not (root / GADGET).exists()


@pytest.mark.parametrize('bound', ['', 'different-controller\n'])
def test_serial_requires_confirmed_binding(gadget, bound):
    """绑定写入后即丢失，或原控制器仍占用时，均不能发布串口。"""
    root, _, run = gadget
    run('setup')
    (root / GADGET / 'functions/ffs.adb/ready').write_text('1\n')
    udc = root / GADGET / 'UDC'
    udc.write_text(bound)
    if not bound:
        (root / 'lost-bind').touch()
    run('activate', False)
    assert udc.read_text() == bound
    assert not (root / 'serial.ready').exists()


def test_disconnect_with_open_serial_and_reconnect(gadget):
    """模拟 adbd 退出、内核自动解绑、控制器消失和恢复，代理必须先释放旧串口。"""
    root, log, run = gadget
    gadget_dir = root / GADGET
    for hostname in ('unoq', 'renamed'):
        (root / 'hostname').write_text(hostname + '\n')
        run('setup')
        (gadget_dir / 'functions/ffs.adb/ready').write_text('1\n')
        run('activate')
        assert (gadget_dir / 'UDC').read_text() == 'controller\n'
        assert (gadget_dir / 'strings/0x409/product').read_text() == f'UNO Q - {hostname}\n'
        assert (gadget_dir / 'strings/0x409/serialnumber').read_text() == '123456\n'
        assert (root / 'serial.ready').is_file()
        (root / 'serial-open').touch()
        (gadget_dir / 'UDC').write_text('\n')
        (root / 'udc/controller').rmdir()
        log.write_text('')
        (root / 'fail_stop').touch()
        run('reset', False)
        assert not (root / 'serial.ready').exists()
        assert (gadget_dir / 'functions/acm.GS0').is_dir()
        (root / 'fail_stop').unlink()
        run('reset')
        assert 'unbind' not in log.read_text()
        assert not (root / 'serial-open').exists()
        assert not gadget_dir.exists()
        (root / 'udc/controller').mkdir()


def test_reset_without_gadget_only_revokes_stale_serial_trigger(gadget):
    root, log, run = gadget
    (root / 'serial.ready').touch()
    (root / 'ffs').mkdir()
    mount = root / 'ffs/.mockmounted'
    mount.write_text('functionfs other\n')
    run('reset')
    assert not (root / 'serial.ready').exists()
    assert mount.read_text() == 'functionfs other\n'
    assert 'stop-serial' not in log.read_text()


def test_foreign_mount_preserved_even_with_stale_gadget(gadget):
    root, log, run = gadget
    run('setup')
    mount = root / 'ffs/.mockmounted'
    mount.write_text('functionfs other\n')
    (root / GADGET / 'functions/ffs.adb/ready').write_text('1\n')
    for action in ('activate', 'reset', 'setup'):
        run(action, False)
        assert mount.read_text() == 'functionfs other\n'
        assert (root / GADGET / 'UDC').read_text() == ''
        assert log.read_text() == ''


@pytest.mark.skipif(not shutil.which('systemd-analyze'), reason='宿主无 systemd 离线检查工具')
def test_systemd_serial_trigger_requires_activation(tmp_path):
    """让 systemd 离线合并 Router 0.10.0 的串口条件和本包配置，不连接宿主服务。"""
    units = tmp_path / 'etc/systemd/system'
    units.mkdir(parents=True)
    proxy = 'arduino-router-serial'
    for suffix in ('path', 'service'):
        directory = f'{proxy}.{suffix}.d'
        shutil.copytree(ROOTFS / 'etc/systemd/system' / directory, units / directory)
    # 仅模拟上游触发条件和最小依赖，测试根中没有 Router、socat 或真实设备。
    (units / f'{proxy}.path').write_text('[Path]\nPathExists=/dev/ttyGS0\n')
    (units / f'{proxy}.service').write_text(
        '[Unit]\nConditionPathExists=/dev/ttyGS0\n[Service]\nExecStart=/bin/true\n'
    )
    (tmp_path / 'bin').mkdir()
    (tmp_path / 'bin/true').touch(mode=0o755)
    for target in ('basic', 'sysinit', 'paths', 'shutdown'):
        (units / f'{target}.target').write_text('[Unit]\nDefaultDependencies=no\n')

    result = subprocess.run(
        ['systemd-analyze', 'verify', f'--root={tmp_path}', '--generators=no', '--man=no',
         f'{proxy}.path', f'{proxy}.service'],
        capture_output=True, text=True, timeout=10,
        env={'PATH': os.defpath, 'SYSTEMD_LOG_LEVEL': 'debug', 'LC_ALL': 'C'},
    )
    assert result.returncode == 0, result.stderr
    lines = [line.strip() for line in (result.stdout + result.stderr).splitlines()]
    assert [line for line in lines if line.startswith('PathExists:')] == [
        f'PathExists: {SERIAL_READY}'
    ]
    assert {line.split()[1] for line in lines if line.startswith('ConditionPathExists:')} == {
        '/dev/ttyGS0', SERIAL_READY,
    }

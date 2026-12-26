# UNO Q 设备树与实板验证

本目录提供载板设备树检查、MCU/Linux 双向 RPC（远程过程调用）验证与只读运行信息采集。
整体环境、上传方式和实测范围见[UNO Q 板卡文档](../../../docs/boards/arduino-uno-q.md)。

## 载板设备树

将 [verify_carrier.py](verify_carrier.py) 放到 UNO Q，在脚本所在目录执行以下命令。
EFI 分区限制为 root 读取，先核对挂载点和脚本内容。

```bash
findmnt --mountpoint /boot/efi
sudo python3 verify_carrier.py
```

脚本读取出厂 base 和 9 个 DTBO，按官方合并顺序在临时目录生成 36 种组合，
核对摄像头供电、时钟、复位、数据通道数、LED 及屏幕和 USB-C 输出的选择。
它不会改变活动设备树、下次启动选项或 MCU。若报告某个引用失效，
先确认板端使用同版内核构建的私有合并器及配套 EFI 镜像。
操作摄像头、显示和触摸仍需对应硬件实测。

## Bridge 测试

`bridge_validation/bridge_validation.ino` 提供 `flange.echo` 回显，每秒通过
`flange.tick` 向 Linux 发送递增计数，使用 core 0.90.0、RouterBridge 0.4.3。
上传会替换 MCU 程序；官方 `flash_sketch.cfg` 还会检查 Zephyr 基础固件，不匹配时一起重写。
执行前按板卡说明核对实际写入范围。

在已加载测试 sketch、能访问 `/run/arduino-router.sock` 且安装 msgpack 的 Linux 环境中，
运行 `python3 verify_bridge.py`，例如把该文件放入板上官方 Python App 容器后执行。
脚本注册通知接口，在 15 秒内检查三次回显和至少三个连续 MCU 计数；成功时打印“双向 Bridge 通过”的结果行。
它不执行刷写，不以 Router 版本查询代替 MCU 通信。

2026-11-08，UNO Q 4GB/32GB、`default-debug`、官方 python-apps-base 0.12.0 已完成上传与实测：
三次回显正确，计数为 18、19、20；Router 重启后约 6 秒恢复通信。此结果不覆盖 PC 端 ADB/网络上传。

## 只读运行信息采集

`collect_runtime.py` 在宿主使用 ADB（Android 调试桥）采集板卡、槽位、服务、网络和日志，
必须指定 `--serial` 与 `--output`。可先运行 `python3 collect_runtime.py --help` 查看参数。
脚本先核对板卡 compatible，再读取镜像标识、EFI 挂载、载板当前和下次配置、
板载 LED 别名、串口及网络服务状态。报告中的设备枚举不等于完整功能验收。

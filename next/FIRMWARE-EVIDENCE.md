# 新实现的固件事实与验证范围

目标：p67 / 3.101.043。固件不进入源码或发布源包。

## 已获取并核对的镜像

- 归档来源：[GitHub 固件镜像仓库](https://github.com/hrk666666/firmware-archives-public)。
- 包名：`miwear.watch.p67tc_v3.101.043_full_a4ce8564.bin`。
- [归档发布文件](https://github.com/hrk666666/firmware-archives-public/releases/download/firmware-miwear.watch.p67tc-v3.101.043-feeb89d7/miwear.watch.p67tc_v3.101.043_full_a4ce8564.bin)。
- ZIP 内文件：`vela_ap.bin`，13,795,728 字节。
- AP SHA-256：`519307675665e4866d722a8119a98589c397b614ac3294cb87bfc86de45756ec`。
- 首次完整包下载被截断；AP 的完整 Deflate 流、ZIP 数据描述符中的 CRC/长度及上述预期 SHA-256 均验证通过，因此只使用这个完整 AP，不使用截断包刷机。
- 随后通过 HTTP Range 读取 ZIP 中央目录及 AP 压缩条目独立提取，再次通过 CRC、长度和 SHA-256 核对。
- 当前开发副本存于工作区仓库外 `.tools/firmware/vela_ap_3.101.043.bin`。

## 物理地址与重定位

AP 执行/数据视图为 `0x0C0C0000` / `0x2C0C0000`。两项启动拷贝记录位于 AP 文件偏移 `0xAA8`、`0xB20`，描述 SRAM/PSRAM 源、目的与末端。
源/目标值是从已有地址研究得到线索后，在精确 AP 中重新核对的数据事实，不是复制旧 Chaos 的页面或业务实现。
新探针自行校验表项并填充数据与指令别名，再执行原始指令。

此前“跳到未映射地址”的结果只说明探针缺少映射，不能据此断定这些目标都是缺失的 ROM。本次两个事件入口实际落在启动搬运代码内，已补充映射并验证。

| 接口地址 | 已验证行为 | 限制 |
|---|---|---|
| `0x0C13CD55` | 读取 display 水平分辨率 | 合成的存活对象布局，不是物理显示 |
| `0x0C13CD75` | 读取 display 垂直分辨率 | 同上 |
| `0x0C588211` | 原入口跳转至搬运段，读取事件 code | 合成事件；未验证事件派发全链 |
| `0x0C588311` | 原入口跳转至搬运段，读取 user_data | 不证明该指针仍然存活 |

探针对四组 display 数值和四组 event code 执行共 16 项原指令检查；没有用返回固定成功的替身取代这四个接口。

运行：

```sh
python next/tools/verify_firmware.py /path/to/vela_ap.bin --output /path/to/report.json
```

工具依赖 Unicorn，仅用于开发验证，不进入设备运行时。错误 SHA 或长度会在执行任何固件函数前拒绝。

## 新 Rust ARM 代码与固件组合检查

`abi-probe` 是开发用 ELF，不是安装器或设备模块。`verify_arm_probe.py` 载入此 ELF 和经过完整指纹检查的 AP，执行真实编译的 Rust 入口：

- 三组尺寸/事件输入：新平台封装调用上述固件函数，并核对返回值。
- 修改构建指纹、传入空 display：新 ARM 封装分别拒绝。
- 新降采样 → 盒式卷积 → 双线性放大链在 ARM 仿真中执行，192 个输出字节与独立 Python 数学参考逐字节一致。

上述 5 个 ABI 用例和图像输出检查已通过。运行命令见 [验证工具说明](tools/README.md)。
这些结果验证了最小边界和算法组合，仍未证明完整设备功能或帧率。

## 尚未证明的内容

原生页面注册与销毁、hook 安装/恢复、GPU 和缓存、蓝牙载波、文件系统/断电语义、完整模块加载以及真实触摸行为仍待分别验证。
`next/platform` 仅暴露上述已探测的读取边界；本身不是可安装模块，也不伪造完整 UI。
AP 的版本字符串及构建字符串可用于运行时的额外检查，但不能替代发布端完整镜像指纹验证。
